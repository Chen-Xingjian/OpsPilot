"""Bounded exact-ARN secret retrieval and version-aware database connections."""

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import boto3  # type: ignore[import-untyped]
import botocore.session  # type: ignore[import-untyped]
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.credentials import ContainerProvider  # type: ignore[import-untyped]
from botocore.utils import ContainerMetadataFetcher  # type: ignore[import-untyped]
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.exc import DisconnectionError

from app.cloud.config import (
    POD_TOKEN,
    POD_URI,
    RDS_CA,
    REGION,
    CloudConfig,
    CloudTarget,
)

CACHE_SECONDS = 60.0


class CredentialsUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("Cloud database credentials are unavailable")


class SecretClient(Protocol):
    def get_secret_value(self, **kwargs: str) -> dict[str, Any]: ...


class _BoundedMetadataFetcher(ContainerMetadataFetcher):  # type: ignore[misc]
    TIMEOUT_SECONDS = 2
    RETRY_ATTEMPTS = 1
    SLEEP_TIME = 0


def secret_client() -> SecretClient:
    # Use only the injected EKS credential provider. No static/profile/instance
    # credentials can silently take priority over the associated workload role.
    session = botocore.session.Session()
    provider = ContainerProvider(
        environ={
            "AWS_CONTAINER_CREDENTIALS_FULL_URI": POD_URI,
            "AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE": POD_TOKEN,
        },
        fetcher=_BoundedMetadataFetcher(),
    )
    session.get_component("credential_provider").providers = [provider]
    return cast(
        SecretClient,
        boto3.Session(botocore_session=session).client(
            "secretsmanager",
            region_name=REGION,
            endpoint_url="https://secretsmanager.ap-southeast-1.amazonaws.com",
            config=Config(
                connect_timeout=2,
                read_timeout=3,
                retries={"total_max_attempts": 1},
                proxies={},
                ignore_configured_endpoint_urls=True,
            ),
        ),
    )


@dataclass(frozen=True)
class Credentials:
    version: str
    password: str = field(repr=False)
    reader_password: str | None = field(default=None, repr=False)


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise CredentialsUnavailable()
    return value


def parse_secret(config: CloudConfig, response: dict[str, Any]) -> Credentials:
    try:
        body = response["SecretString"]
        version = response["VersionId"]
        if (
            response["ARN"] != config.secret_arn
            or not isinstance(response["VersionStages"], list)
            or "AWSCURRENT" not in response["VersionStages"]
            or not isinstance(body, str)
            or len(body.encode()) > 8192
            or not isinstance(version, str)
            or re.fullmatch(r"[A-Za-z0-9-]{32,64}", version) is None
        ):
            raise CredentialsUnavailable()
        value = json.loads(body, object_pairs_hook=_object)
        keys = {"host", "port", "dbname", "username", "password"}
        if config.role == "api":
            keys |= {"reader_username", "reader_password"}
        if not isinstance(value, dict) or set(value) != keys:
            raise CredentialsUnavailable()
        if (
            value["host"] != config.host
            or type(value["port"]) is not int
            or value["port"] != 5432
            or value["dbname"] != config.database
            or value["username"] != config.username
            or (config.role == "api" and value["reader_username"] != "opspilot_reader")
        ):
            raise CredentialsUnavailable()
        passwords = [value["password"]]
        if config.role == "api":
            passwords.append(value["reader_password"])
        if any(
            not isinstance(p, str) or not re.fullmatch(r"[\x21-\x7e]{24,128}", p)
            for p in passwords
        ) or len(set(passwords)) != len(passwords):
            raise CredentialsUnavailable()
        return Credentials(version, value["password"], value.get("reader_password"))
    except Exception:
        raise CredentialsUnavailable() from None


class SecretCache:
    def __init__(
        self,
        config: CloudConfig,
        client: SecretClient,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self.client = client
        self.clock = clock
        self._lock = threading.Lock()
        self._value: Credentials | None = None
        self._expires = 0.0
        self._retry_after = 0.0

    def current(self) -> Credentials:
        with self._lock:
            now = self.clock()
            if self._value is not None and now < self._expires:
                return self._value
            if now < self._retry_after:
                raise CredentialsUnavailable()
            # Expired credentials are never a fallback after refresh failure.
            self._value = None
            try:
                value = parse_secret(
                    self.config,
                    self.client.get_secret_value(
                        SecretId=self.config.secret_arn,
                        VersionStage="AWSCURRENT",
                    ),
                )
            except Exception:
                self._retry_after = self.clock() + 5.0
                raise CredentialsUnavailable() from None
            self._retry_after = 0.0
            self._value, self._expires = value, self.clock() + CACHE_SECONDS
            return value


def engine_for(
    config: CloudConfig, cache: SecretCache, *, reader: bool = False
) -> Engine:
    if cache.config != config:
        raise ValueError("Cloud credentials must match the selected target")
    engine = create_engine(
        config.url(reader=reader),
        hide_parameters=True,
        echo=False,
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=0,
        pool_timeout=3,
        pool_recycle=60,
        connect_args={
            "connect_timeout": 3,
            "sslmode": "verify-full",
            "sslrootcert": str(RDS_CA),
            "options": "-c statement_timeout=5000 -c lock_timeout=2000 "
            "-c idle_in_transaction_session_timeout=10000",
        },
    )

    @event.listens_for(engine, "do_connect")
    def connect(dialect: Any, record: Any, args: Any, params: Any) -> None:
        credentials = cache.current()
        password = credentials.reader_password if reader else credentials.password
        if password is None:
            raise CredentialsUnavailable()
        params["password"] = password
        record.info["secret_version"] = credentials.version

    @event.listens_for(engine, "checkout")
    def checkout(connection: Any, record: Any, proxy: Any) -> None:
        if record.info.get("secret_version") != cache.current().version:
            # SQLAlchemy discards this connection and reconnects with the newly
            # retrieved version before it can be returned to application code.
            raise DisconnectionError("Cloud database credential version changed")
        CloudTarget(config).verify_checkout(connection, reader=reader)

    return engine
