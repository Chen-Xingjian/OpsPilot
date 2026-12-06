"""Code-defined runtime contracts, never executable retrieved instructions."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SKILL_VERSION: Literal["delay-follow-up-v1"] = "delay-follow-up-v1"
CONTEXT_VERSION = "order-context-v1"
MAX_CONTEXT_UNITS = 8192
CONTEXT_TTL_SECONDS = 60

FindingCode = Literal["informational", "follow_up_available", "insufficient_evidence"]
Phase = Literal[
    "route", "retrieve", "tool", "confirmation", "completed", "failed", "cancelled"
]


class SkillInput(BaseModel):
    """The selected runtime skill accepts no actor, tool name or authority field."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    order_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    query: str = Field(min_length=1, max_length=2000)

    @field_validator("query")
    @classmethod
    def query_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A bounded question is required")
        return value


@dataclass(frozen=True)
class RuntimeSkill:
    """Immutable metadata, with execution provided only by trusted worker code."""

    name: str
    version: str
    input_schema: str
    allowed_tools: tuple[str, ...]
    output_schema: str
    phases: tuple[Phase, ...]
    stop_conditions: tuple[str, ...]
    context_version: str
    max_context_units: int
    max_model_calls: int
    max_output_tokens: int
    conversation_memory: str
    source_of_truth: str


_DELAY = RuntimeSkill(
    name="delay_follow_up",
    version=SKILL_VERSION,
    input_schema="order-question-v1",
    allowed_tools=("lookup_order", "retrieve_policies", "evaluate_delay_rule"),
    output_schema="delay-finding-v1",
    phases=(
        "route",
        "retrieve",
        "tool",
        "confirmation",
        "completed",
        "failed",
        "cancelled",
    ),
    stop_conditions=(
        "Await confirmation without creating a grant or effect",
        "Complete a read-only informational or insufficient-evidence finding",
        "Stop on cancellation, expired context, incompatible version or lost authority",
        "Stop at durable step, attempt, context-unit or deadline limits",
    ),
    context_version=CONTEXT_VERSION,
    max_context_units=MAX_CONTEXT_UNITS,
    max_model_calls=0,
    max_output_tokens=0,
    conversation_memory="disabled",
    source_of_truth=(
        "Currently authorized PostgreSQL records and verified policy sources"
    ),
)
SKILLS = MappingProxyType({(_DELAY.name, _DELAY.version): _DELAY})


def get_skill(
    name: str = "delay_follow_up", version: str = SKILL_VERSION
) -> RuntimeSkill:
    """Only code-defined names and versions can be selected; no dynamic loader."""
    try:
        return SKILLS[(name, version)]
    except (KeyError, TypeError):
        raise ValueError("Unsupported runtime skill version") from None


class ContextLimitError(ValueError):
    """Selected context is not bounded, canonical JSON data."""


def context_units(value: Mapping[str, object]) -> int:
    """Reserve UTF-8 bytes conservatively; this is not provider token usage.

    The worker selects only the current authorized order/question/finding and
    provenance fields. Temporary context is private, run-scoped and expires;
    it never becomes cross-run conversation memory or authoritative stored facts.
    """
    try:
        encoded = json.dumps(
            dict(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError, UnicodeError):
        raise ContextLimitError("Invalid selected context") from None
    if len(encoded) > MAX_CONTEXT_UNITS:
        raise ContextLimitError("Selected context exceeds its budget")
    return len(encoded)
