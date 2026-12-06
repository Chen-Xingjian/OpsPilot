"""Trusted local-container configuration; no request may select a target."""

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import URL, make_url

HOST = "opspilot-db"
SCHEMA = "0009_operational_metrics"
OWNER_FILE = Path("/run/opspilot/owner-token")
TLS_DIRECTORY = Path("/run/opspilot/tls")
BOOTSTRAP_DIRECTORY = Path("/run/opspilot/bootstrap")


def secret_file(path: Path, pattern: str) -> str:
    # Kubernetes projected Secrets use symlinks. Read a fixed trusted path with
    # a strict bound, rather than accepting caller-selected paths or large files.
    with path.open("rb") as stream:
        value = stream.read(257)
    if re.fullmatch(pattern.encode(), value) is None:
        raise ValueError("Invalid mounted local-container secret")
    return value.decode("ascii")


def target_url(value: str, role: str) -> URL:
    try:
        url = make_url(value)
        valid = (
            url.drivername == "postgresql+psycopg"
            and url.host == HOST
            and url.port == 5432
            and re.fullmatch(r"opspilot_n20_[a-f0-9]{32}", url.database or "")
            and url.username == role
            and isinstance(url.password, str)
            and 24 <= len(url.password) <= 128
            and not url.query
        )
    except Exception:
        valid = False
    if not valid:
        raise ValueError("Invalid isolated local-container database target")
    return url


@dataclass(frozen=True)
class ContainerTarget:
    app_url: URL = field(repr=False)
    reader_url: URL = field(repr=False)
    marker: str = field(repr=False)

    def __post_init__(self) -> None:
        app = target_url(
            self.app_url.render_as_string(hide_password=False), "opspilot_app"
        )
        reader = target_url(
            self.reader_url.render_as_string(hide_password=False), "opspilot_reader"
        )
        if (
            app.database != reader.database
            or app.password == reader.password
            or re.fullmatch(r"opspilot-n20:[a-f0-9]{64}", self.marker) is None
        ):
            raise ValueError("Inconsistent isolated local-container configuration")

    @classmethod
    def from_environment(cls) -> "ContainerTarget":
        if (
            os.environ.get("OPSPILOT_CONTAINER_PROFILE") != "n20-local"
            or os.environ.get("OPSPILOT_N20_DATABASE_HOST") != HOST
            or os.environ.get("OPSPILOT_N20_OWNER_TOKEN_FILE", str(OWNER_FILE))
            != str(OWNER_FILE)
            or os.environ.get("OPSPILOT_DEV_IDENTITY", "false") != "false"
        ):
            raise ValueError("Explicit isolated local-container profile is required")
        token = secret_file(OWNER_FILE, r"[0-9a-f]{64}")
        try:
            return cls(
                target_url(os.environ["OPSPILOT_DATABASE_URL"], "opspilot_app"),
                target_url(
                    os.environ["OPSPILOT_ANALYTICS_DATABASE_URL"], "opspilot_reader"
                ),
                "opspilot-n20:" + hashlib.sha256(token.encode()).hexdigest(),
            )
        except KeyError:
            raise ValueError(
                "Incomplete isolated local-container configuration"
            ) from None

    def verify(self, connection: Connection, *, schema: bool = True) -> None:
        row = connection.execute(
            text(
                "SELECT current_database(), shobj_description(oid,'pg_database') "
                "FROM pg_database WHERE datname=current_database()"
            )
        ).one()
        if row[0] != self.app_url.database or row[1] != self.marker:
            raise ValueError("Local-container database ownership is unverified")
        if (
            schema
            and connection.scalar(text("SELECT version_num FROM alembic_version"))
            != SCHEMA
        ):
            raise ValueError("Local-container schema is not ready")


def engine_for(url: URL) -> Engine:
    return create_engine(
        url,
        hide_parameters=True,
        echo=False,
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=0,
        pool_timeout=3,
        connect_args={
            "connect_timeout": 3,
            "options": "-c statement_timeout=5000 -c lock_timeout=2000 "
            "-c idle_in_transaction_session_timeout=10000",
        },
    )
