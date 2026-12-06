"""Trusted deployment configuration for the bounded Cognito adapter."""

import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


@dataclass(frozen=True)
class AuthConfig:
    issuer: str
    client_id: str
    domain: str
    origin: str
    database_url: str = field(repr=False)
    client_secret: str | None = field(default=None, repr=False)
    session_seconds: int = 3600

    def __post_init__(self) -> None:
        if not re.fullmatch(
            r"https://cognito-idp\.ap-southeast-1\.amazonaws\.com/ap-southeast-1_[A-Za-z0-9]+",
            self.issuer,
        ):
            raise ValueError("A Singapore Cognito issuer is required")
        if not re.fullmatch(r"[a-z0-9]{1,128}", self.client_id):
            raise ValueError("Invalid Cognito client identifier")
        if not re.fullmatch(
            r"https://[a-z0-9-]+\.auth\.ap-southeast-1\.amazoncognito\.com", self.domain
        ):
            raise ValueError("A Singapore Cognito hosted domain is required")
        parsed = urlsplit(self.origin)
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", self.origin):
            raise ValueError("The application origin must be an exact HTTPS origin")
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("Invalid HTTPS port")
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("The application origin must be an exact HTTPS origin")
        if not 60 <= self.session_seconds <= 3600:
            raise ValueError("Session duration must be between 60 and 3600 seconds")
        try:
            database = make_url(self.database_url)
        except ArgumentError:
            raise ValueError("Shared PostgreSQL sessions are required") from None
        if (
            database.drivername != "postgresql+psycopg"
            or not database.host
            or not database.database
            or database.query
        ):
            raise ValueError("Shared PostgreSQL sessions are required")

    @property
    def callback_url(self) -> str:
        return self.origin + "/api/auth/callback"

    @classmethod
    def from_environment(cls) -> "AuthConfig | None":
        enabled = os.environ.get("OPSPILOT_AUTH_ENABLED", "false")
        if enabled not in {"true", "false"}:
            raise ValueError("OPSPILOT_AUTH_ENABLED must be true or false")
        if enabled == "false":
            return None
        try:
            return cls(
                issuer=os.environ["OPSPILOT_COGNITO_ISSUER"],
                client_id=os.environ["OPSPILOT_COGNITO_CLIENT_ID"],
                domain=os.environ["OPSPILOT_COGNITO_DOMAIN"],
                origin=os.environ["OPSPILOT_AUTH_ORIGIN"],
                database_url=os.environ["OPSPILOT_DATABASE_URL"],
                client_secret=os.environ.get("OPSPILOT_COGNITO_CLIENT_SECRET"),
            )
        except (KeyError, ValueError):
            raise ValueError(
                "Authentication configuration is incomplete or invalid"
            ) from None
