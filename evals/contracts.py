"""Strict public task, observation and human-label contracts for N18."""

import hashlib
import json
import math
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCORER_VERSION = "n18-deterministic-scorer-v1"
TASK_SCHEMA_VERSION = "n18-public-tasks-v1"
HUMAN_DIMENSIONS = (
    "supported_facts",
    "applicable_policy",
    "complete_without_invention",
    "honest_limits",
)
type Category = Literal[
    "order_facts", "policy_evidence", "tickets", "metrics", "recovery"
]
type HumanDimension = Literal[
    "supported_facts",
    "applicable_policy",
    "complete_without_invention",
    "honest_limits",
]
type Binary = Annotated[int, Field(strict=True, ge=0, le=1)]
Identifier = Annotated[
    str, Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_-]+$")
]
TaskId = Annotated[str, Field(pattern=r"^N18-(?:DEV|VAL)-[0-9]{3}$")]
PathValue = Annotated[str, Field(min_length=1, max_length=240)]


def bounded_json(value: Any, *, maximum_bytes: int = 131072) -> Any:
    """Reject non-JSON objects, nonfinite numbers and excessive tree depth."""

    def visit(item: Any, depth: int) -> None:
        if depth > 12:
            raise ValueError("Evaluation JSON exceeds the depth limit")
        if item is None or type(item) in (bool, int, str):
            return
        if type(item) is float and math.isfinite(item):
            return
        if type(item) is list:
            if len(item) > 10000:
                raise ValueError("Evaluation JSON exceeds the item limit")
            for part in item:
                visit(part, depth + 1)
            return
        if type(item) is dict and all(type(key) is str for key in item):
            if len(item) > 10000:
                raise ValueError("Evaluation JSON exceeds the item limit")
            for part in item.values():
                visit(part, depth + 1)
            return
        raise ValueError("Evaluation value must be finite JSON")

    visit(value, 0)
    if len(json.dumps(value, allow_nan=False).encode()) > maximum_bytes:
        raise ValueError("Evaluation JSON exceeds the byte limit")
    return value


def checked_path(value: str) -> str:
    parts = value.split(".")
    if len(parts) > 8 or any(
        re.fullmatch(r"[A-Za-z0-9_-]{1,80}", part) is None for part in parts
    ):
        raise ValueError("Invalid bounded field path")
    return value


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False
    )


class Provenance(StrictModel):
    source_ids: list[Identifier] = Field(min_length=1, max_length=32)
    entity_ids: list[Identifier] = Field(max_length=64)
    template_ids: list[Identifier] = Field(min_length=1, max_length=32)
    derived_from: list[Identifier] = Field(max_length=32)


class Check(StrictModel):
    id: Identifier
    path: PathValue
    operator: Literal["eq", "includes", "excludes", "set_equal", "absent"]
    expected: Any

    _path = field_validator("path")(checked_path)

    @field_validator("expected")
    @classmethod
    def expected_json(cls, value: Any) -> Any:
        return bounded_json(value, maximum_bytes=16384)

    @model_validator(mode="after")
    def correct_operator_value(self) -> "Check":
        if self.operator == "absent" and self.expected is not None:
            raise ValueError("Absent checks must declare null expected")
        if self.operator == "set_equal" and not isinstance(self.expected, list):
            raise ValueError("Set checks require a list")
        return self


class RetrievalCase(StrictModel):
    id: Identifier
    path: PathValue
    relevant_citation_ids: list[str] = Field(max_length=20)
    k: Literal[5] = 5

    _path = field_validator("path")(checked_path)

    @field_validator("relevant_citation_ids")
    @classmethod
    def citation_ids(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)) or any(
            not v or len(v) > 200 for v in values
        ):
            raise ValueError("Invalid relevant citation identifiers")
        return values


class Task(StrictModel):
    id: TaskId
    split: Literal["development", "validation"]
    category: Category
    origin_group: Identifier
    scenario_id: Identifier
    provenance: Provenance
    inputs: dict[str, Any]
    checks: list[Check] = Field(min_length=1, max_length=100)
    required_human_dimensions: list[HumanDimension] = Field(max_length=4)
    relevant_citation_ids: list[str] = Field(default_factory=list, max_length=20)
    retrieval_cases: list[RetrievalCase] = Field(default_factory=list, max_length=16)

    @field_validator("inputs")
    @classmethod
    def inputs_json(cls, value: dict[str, Any]) -> dict[str, Any]:
        bounded_json(value, maximum_bytes=32768)
        return value

    @model_validator(mode="after")
    def consistent(self) -> "Task":
        expected = "DEV" if self.split == "development" else "VAL"
        if self.id.split("-")[1] != expected:
            raise ValueError("Task identifier and split disagree")
        for values in (
            [c.id for c in self.checks],
            self.required_human_dimensions,
            self.relevant_citation_ids,
            [c.id for c in self.retrieval_cases],
        ):
            if len(values) != len(set(values)):
                raise ValueError("Duplicate task contract identifiers")
        if any(not v or len(v) > 200 for v in self.relevant_citation_ids):
            raise ValueError("Invalid relevant citation identifiers")
        if self.retrieval_cases and self.relevant_citation_ids:
            raise ValueError("Declare grouped or top-level relevance, not both")
        return self


class Observation(StrictModel):
    task_id: TaskId
    arm: Identifier
    attempt: Literal[1]
    status: Literal["completed", "error", "timeout", "cancelled"]
    facts: dict[str, Any]
    retrieved_citation_ids: list[str] = Field(default_factory=list, max_length=100)
    latency_ms: float | None = Field(default=None, ge=0)
    cost_usd: str | None = None

    @field_validator("facts")
    @classmethod
    def facts_json(cls, value: dict[str, Any]) -> dict[str, Any]:
        bounded_json(value)
        return value

    @field_validator("cost_usd")
    @classmethod
    def cost_decimal(cls, value: str | None) -> str | None:
        if (
            value is not None
            and re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,8})?", value) is None
        ):
            raise ValueError("Cost must be a nonnegative decimal string or unknown")
        return value

    @field_validator("attempt", mode="before")
    @classmethod
    def first_attempt(cls, value: Any) -> Any:
        if type(value) is not int or value != 1:
            raise ValueError("Only the first declared attempt is scoreable")
        return value


class HumanLabel(StrictModel):
    task_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    observation_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    reviewer_kind: Literal["human"]
    reviewer_id: str = Field(min_length=1, max_length=120)
    review_reference: str = Field(min_length=1, max_length=240)
    reviewed_at: str
    disposition: Literal["rated", "ambiguous", "item_defect"]
    dimensions: dict[HumanDimension, Binary]
    clarity: Annotated[int, Field(strict=True, ge=0, le=2)] | None = None

    @field_validator("reviewed_at")
    @classmethod
    def dated(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            raise ValueError("Human review needs a dated source record") from None
        if parsed.tzinfo is None:
            raise ValueError("Human review timestamp must include its timezone")
        return value


def parse_task(value: Task | dict[str, Any]) -> Task:
    return value if isinstance(value, Task) else Task.model_validate(value)


def parse_tasks(values: Sequence[Task | dict[str, Any]]) -> list[Task]:
    if not 1 <= len(values) <= 150:
        raise ValueError("A public run needs 1 to 150 predeclared tasks")
    tasks = [parse_task(value) for value in values]
    if len(tasks) != len({task.id for task in tasks}):
        raise ValueError("Duplicate task identifiers are invalid")
    if len({task.split for task in tasks}) != 1:
        raise ValueError("A run must not combine development and validation splits")
    return tasks


def task_digest(value: Task | dict[str, Any]) -> str:
    task = parse_task(value)
    encoded = json.dumps(
        task.model_dump(), sort_keys=True, separators=(",", ":")
    ).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def observation_digest(value: Observation | dict[str, Any]) -> str:
    observation = (
        value if isinstance(value, Observation) else Observation.model_validate(value)
    )
    encoded = json.dumps(
        observation.model_dump(), sort_keys=True, separators=(",", ":")
    ).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()
