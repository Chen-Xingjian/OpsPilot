"""One bounded metric contract and explicit fixed historical cohort semantics."""

from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "service-metrics-v1"
CUTOFF = "2026-10-01T00:00:00Z"
MAX_DAYS = 31
MAX_COHORT_ROWS = 10000
MAX_RESPONSE_BYTES = 32768
SMALL_COHORT = 20


class MetricQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    metric: Literal["delayed_order_rate"] = "delayed_order_rate"
    region: Literal["SG", "MY"]
    group_by: Literal["day"] = "day"
    baseline_start: str = Field(pattern=r"^2026-\d{2}-\d{2}$")
    baseline_end: str = Field(pattern=r"^2026-\d{2}-\d{2}$")
    current_start: str = Field(pattern=r"^2026-\d{2}-\d{2}$")
    current_end: str = Field(pattern=r"^2026-\d{2}-\d{2}$")

    @model_validator(mode="after")
    def windows(self) -> Self:
        bs, be, cs, ce = self.dates()
        days = (be - bs).days
        if (
            not 1 <= days <= MAX_DAYS
            or (ce - cs).days != days
            or not (be <= cs or ce <= bs)
            or min(bs, cs) < date(2026, 9, 1)
            or max(be, ce) > date(2026, 10, 1)
        ):
            raise ValueError("Equal bounded nonoverlapping fixture windows required")
        return self

    def dates(self) -> tuple[date, date, date, date]:
        return (
            date.fromisoformat(self.baseline_start),
            date.fromisoformat(self.baseline_end),
            date.fromisoformat(self.current_start),
            date.fromisoformat(self.current_end),
        )


class AnalyticsUnavailable(Exception):
    """A safe unavailable result, never a manufactured empty aggregate."""
