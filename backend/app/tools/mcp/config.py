"""Trusted host configuration, separate from every model-controlled argument."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.db.migrate import local_url


@dataclass(frozen=True)
class TrustedBinding:
    database_url: str = field(repr=False)
    session_token: str = field(repr=False)
    run_id: str

    def __post_init__(self) -> None:
        try:
            local_url(self.database_url)
            valid = (
                re.fullmatch(r"[A-Za-z0-9_-]{43}", self.session_token) is not None
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", self.run_id)
                is not None
            )
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise ValueError("Invalid local MCP host binding")

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> "TrustedBinding":
        if (
            environment.get("OPSPILOT_ENV") != "development"
            or environment.get("OPSPILOT_MCP_ENABLED") != "local-read-only"
        ):
            raise ValueError("Local read-only MCP is disabled")
        try:
            return cls(
                environment["OPSPILOT_DATABASE_URL"],
                environment["OPSPILOT_MCP_SESSION_TOKEN"],
                environment["OPSPILOT_MCP_RUN_ID"],
            )
        except KeyError:
            raise ValueError("Incomplete local MCP host binding") from None
