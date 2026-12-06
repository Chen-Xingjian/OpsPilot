"""Fail-closed activation of the explicitly local development identity."""

import os
from dataclasses import dataclass
from typing import Literal

type Environment = Literal["development", "staging", "production"]


@dataclass(frozen=True)
class Settings:
    """Trusted process configuration; request values never populate this object."""

    environment: Environment = "production"
    development_identity: bool = False

    def __post_init__(self) -> None:
        if self.environment not in {"development", "staging", "production"}:
            raise ValueError("Unsupported OPSPILOT_ENV")
        if type(self.development_identity) is not bool:
            raise ValueError("OPSPILOT_DEV_IDENTITY must be a boolean")
        if self.development_identity and self.environment != "development":
            raise ValueError(
                "Development identity requires the development environment"
            )

    @classmethod
    def from_environment(cls) -> "Settings":
        environment = os.environ.get("OPSPILOT_ENV", "production")
        identity = os.environ.get("OPSPILOT_DEV_IDENTITY", "false")
        if environment not in {"development", "staging", "production"}:
            raise ValueError("Unsupported OPSPILOT_ENV")
        if identity not in {"true", "false"}:
            raise ValueError("OPSPILOT_DEV_IDENTITY must be exactly true or false")
        # Explicit branches preserve the Literal type without coercing input.
        if environment == "development":
            return cls("development", identity == "true")
        if environment == "staging":
            return cls("staging", identity == "true")
        return cls("production", identity == "true")
