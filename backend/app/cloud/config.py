"""Explicit Singapore cloud target with no secret values or caller-selected DSNs."""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlsplit

from sqlalchemy import Connection, text
from sqlalchemy.engine import URL

from app.auth.config import AuthConfig
from app.container.config import SCHEMA

REGION = "ap-southeast-1"
TLS_DIRECTORY = Path("/run/opspilot/cloud-tls")
RDS_CA = Path("/run/opspilot/rds-ca/bundle.pem")
POD_TOKEN = (
    "/var/run/secrets/pods.eks.amazonaws.com/serviceaccount/eks-pod-identity-token"
)
POD_URI = "http://169.254.170.23/v1/credentials"


IDENTITY_SQL = (
    "SELECT current_database(), current_user, "
    "(SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())"
)
ROLE_SAFETY_SQL = (
    "SELECT current_user=session_user AND NOT (rolsuper OR rolcreatedb OR "
    "rolcreaterole OR rolreplication OR rolbypassrls OR rolinherit) "
    "AND NOT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid) "
    "AND NOT has_schema_privilege(current_user,'public','CREATE') "
    "AND NOT has_database_privilege(current_user,current_database(),'TEMP') "
    "FROM pg_roles WHERE rolname=current_user"
)
RUNTIME_SAFETY_SQL = (
    "SELECT NOT has_table_privilege(current_user,'alembic_version',"
    "'INSERT,UPDATE,DELETE,TRUNCATE') "
    "AND NOT has_table_privilege(current_user,'orders',"
    "'INSERT,UPDATE,DELETE,TRUNCATE') "
    "AND NOT has_column_privilege(current_user,'orders','amount','UPDATE') "
    "AND NOT has_column_privilege(current_user,'memberships','role','UPDATE') "
    "AND NOT EXISTS(SELECT 1 FROM sessions WHERE id LIKE 'n20-session-%')"
)


@dataclass(frozen=True)
class CloudConfig:
    account_id: str
    deployment_id: str
    host: str
    database: str
    secret_arn: str
    role: Literal["api", "worker"]
    origin: str
    issuer: str
    client_id: str
    domain: str
    source_commit: str | None = None
    telemetry_enabled: bool = False

    def __post_init__(self) -> None:
        if (
            type(self.telemetry_enabled) is not bool
            or (
                self.source_commit is not None
                and (
                    not isinstance(self.source_commit, str)
                    or re.fullmatch(r"[a-f0-9]{40}", self.source_commit) is None
                )
            )
            or (self.telemetry_enabled and self.source_commit is None)
        ):
            raise ValueError("Cloud diagnostics require an exact source commit")
        if (
            re.fullmatch(r"[0-9]{12}", self.account_id) is None
            or re.fullmatch(r"opspilot-demo-[a-z0-9-]{1,16}", self.deployment_id)
            is None
            or re.fullmatch(
                r"[a-z][a-z0-9-]{0,62}\.[a-z0-9]+\.ap-southeast-1\.rds\.amazonaws\.com",
                self.host,
            )
            is None
            or not self.host.startswith(self.deployment_id + ".")
            or self.database != "opspilot"
            or self.role not in {"api", "worker"}
            or re.fullmatch(
                rf"arn:aws:secretsmanager:{REGION}:{self.account_id}:secret:"
                rf"/{re.escape(self.deployment_id)}/application/{self.role}-[A-Za-z0-9]{{6}}",
                self.secret_arn,
            )
            is None
        ):
            raise ValueError("Invalid trusted cloud target")
        parsed = urlsplit(self.origin)
        if (
            parsed.port is not None
            or not re.fullmatch(
                r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
                parsed.hostname or "",
            )
            or (parsed.hostname or "").endswith((".localhost", ".local"))
        ):
            raise ValueError("Cloud identity requires a public HTTPS origin")
        self.auth_config()

    @property
    def release_id(self) -> str:
        if self.source_commit is None:
            raise ValueError("An exact cloud source commit is required")
        return "git:" + self.source_commit

    @property
    def username(self) -> str:
        return "opspilot_" + self.role

    def url(self, *, reader: bool = False) -> URL:
        if reader and self.role != "api":
            raise ValueError("Worker has no analytics credential")
        return URL.create(
            "postgresql+psycopg",
            username="opspilot_reader" if reader else self.username,
            host=self.host,
            port=5432,
            database=self.database,
        )

    def auth_config(self) -> AuthConfig:
        # Public PKCE client only. Database credentials never enter this object.
        return AuthConfig(
            self.issuer,
            self.client_id,
            self.domain,
            self.origin,
            self.url().render_as_string(hide_password=True),
        )

    @classmethod
    def from_environment(cls) -> "CloudConfig":
        forbidden = (
            "OPSPILOT_DATABASE_URL",
            "OPSPILOT_ANALYTICS_DATABASE_URL",
            "OPSPILOT_CONTAINER_PROFILE",
            "OPSPILOT_COGNITO_CLIENT_SECRET",
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_SESSION_TOKEN",
            "AWS_PROFILE",
            "AWS_DEFAULT_PROFILE",
            "AWS_WEB_IDENTITY_TOKEN_FILE",
            "AWS_ROLE_ARN",
            "AWS_CONFIG_FILE",
            "AWS_SHARED_CREDENTIALS_FILE",
            "AWS_ENDPOINT_URL",
            "AWS_ENDPOINT_URL_SECRETS_MANAGER",
            "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
            "AWS_CONTAINER_AUTHORIZATION_TOKEN",
        )
        if (
            os.environ.get("OPSPILOT_CLOUD_PROFILE") != "n22-cloud"
            or os.environ.get("OPSPILOT_ENV") != "production"
            or os.environ.get("OPSPILOT_DEV_IDENTITY", "false") != "false"
            or any(os.environ.get(key) for key in forbidden)
            or os.environ.get("AWS_CONTAINER_CREDENTIALS_FULL_URI") != POD_URI
            or os.environ.get("AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE") != POD_TOKEN
        ):
            raise ValueError("Explicit cloud profile and Pod Identity are required")
        try:
            telemetry = os.environ.get("OPSPILOT_CLOUD_TELEMETRY_ENABLED", "false")
            if telemetry not in {"true", "false"}:
                raise ValueError("Invalid cloud telemetry activation")
            return cls(
                account_id=os.environ["OPSPILOT_CLOUD_ACCOUNT_ID"],
                deployment_id=os.environ["OPSPILOT_CLOUD_DEPLOYMENT_ID"],
                host=os.environ["OPSPILOT_CLOUD_RDS_HOST"],
                database=os.environ["OPSPILOT_CLOUD_DATABASE"],
                secret_arn=os.environ["OPSPILOT_CLOUD_SECRET_ARN"],
                role=cast(Literal["api", "worker"], os.environ["OPSPILOT_CLOUD_ROLE"]),
                origin=os.environ["OPSPILOT_AUTH_ORIGIN"],
                issuer=os.environ["OPSPILOT_COGNITO_ISSUER"],
                client_id=os.environ["OPSPILOT_COGNITO_CLIENT_ID"],
                domain=os.environ["OPSPILOT_COGNITO_DOMAIN"],
                source_commit=os.environ.get("OPSPILOT_CLOUD_SOURCE_COMMIT"),
                telemetry_enabled=telemetry == "true",
            )
        except (KeyError, ValueError):
            raise ValueError("Cloud configuration is incomplete or invalid") from None


@dataclass(frozen=True)
class CloudTarget:
    config: CloudConfig

    @property
    def app_url(self) -> URL:
        return self.config.url()

    @property
    def reader_url(self) -> URL:
        return self.config.url(reader=True)

    def verify(self, connection: Connection, *, schema: bool = True) -> None:
        expected_user = self.config.username if schema else "opspilot_reader"
        identity = connection.execute(text(IDENTITY_SQL)).one()
        if identity != (self.config.database, expected_user, True):
            raise ValueError("Cloud database identity or encryption is unverified")
        if schema:
            if (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                != SCHEMA
            ):
                raise ValueError("Cloud schema is not ready")
            if connection.scalar(text(RUNTIME_SAFETY_SQL)) is not True:
                raise ValueError(
                    "Cloud runtime permissions or identity data are unsafe"
                )

    def verify_checkout(self, connection: Any, *, reader: bool) -> None:
        # Validate before returning any pooled connection, not just when an
        # orchestrator happens to call readiness. No business SQL precedes this.
        try:
            with connection.cursor() as cursor:
                cursor.execute(IDENTITY_SQL)
                expected = "opspilot_reader" if reader else self.config.username
                if cursor.fetchone() != (self.config.database, expected, True):
                    raise ValueError("Cloud database identity is unverified")
                cursor.execute(ROLE_SAFETY_SQL)
                if cursor.fetchone() != (True,):
                    raise ValueError("Cloud database role is unsafe")
                if not reader:
                    cursor.execute("SELECT version_num FROM alembic_version")
                    if cursor.fetchone() != (SCHEMA,):
                        raise ValueError("Cloud schema is not ready")
                    cursor.execute(RUNTIME_SAFETY_SQL)
                    if cursor.fetchone() != (True,):
                        raise ValueError("Cloud database permissions are unsafe")
        finally:
            connection.rollback()
