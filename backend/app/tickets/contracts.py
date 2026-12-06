"""Typed exact drafts and fixed action errors; no real customer effect exists."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION = "mock-ticket-v1"
GRANT_SECONDS = 300
EFFECT_SECONDS = 120
MAX_DRAFTS = 8


class DraftPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    order_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    category: Literal["delivery_follow_up"]
    summary: str = Field(min_length=1, max_length=500)

    @field_validator("summary")
    @classmethod
    def exact_summary(cls, value: str) -> str:
        if value != value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("A bounded, single-line exact summary is required.")
        return value


class TicketError(Exception):
    def __init__(self, status_code: int, code: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = {
            "INVALID_REQUEST": "The request parameters are invalid.",
            "ACTION_CONFLICT": "The draft or confirmation is no longer valid.",
            "CONFIRMATION_EXPIRED": "The confirmation expired. Review a new draft.",
            "NOT_ELIGIBLE": "Current evidence does not permit a simulated ticket.",
            "DRAFT_LIMIT": "The draft limit has been reached. Start a new run.",
        }[code]
        super().__init__(self.message)
