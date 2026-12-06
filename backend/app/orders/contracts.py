"""Public facts and evidence contracts omit private fixture ownership fields."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

type OrderId = Annotated[str, Field(pattern=r"^syn-order-[0-9]{6}$")]
type Timestamp = Annotated[
    str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
]


class FrozenModel(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, revalidate_instances="always"
    )


class OrderFacts(FrozenModel):
    order_id: OrderId
    status: Literal["pending", "shipped", "delivered", "cancelled"]
    region: Literal["SG", "MY"]
    currency: Literal["SGD", "MYR"]
    amount: Annotated[str, Field(pattern=r"^(?:0|[1-9][0-9]{0,4})\.[0-9]{2}$")]
    created_at: Timestamp
    promised_at: Timestamp
    delivered_at: Timestamp | None
    cancelled_at: Timestamp | None


class OrderEvidence(FrozenModel):
    evidence_id: Annotated[str, Field(pattern=r"^order:syn-order-[0-9]{6}$")]
    record_id: OrderId
    source: Literal["synthetic-orders"] = "synthetic-orders"
    source_sha256: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
    dataset_version: Literal["synthetic-commerce-v1"] = "synthetic-commerce-v1"
    as_of: Literal["2026-10-01T00:00:00Z"] = "2026-10-01T00:00:00Z"
    facts: OrderFacts


class Answer(FrozenModel):
    text: Annotated[str, Field(min_length=1, max_length=2000)]
    evidence_ids: Annotated[tuple[str, ...], Field(min_length=1, max_length=1)]


class OrderResponse(FrozenModel):
    request_id: str
    scope: Literal["development-only"] = "development-only"
    synthetic: Literal[True] = True
    model: Literal["fake"] = "fake"
    identity_mode: Literal["development"] = "development"
    dataset_version: Literal["synthetic-commerce-v1"] = "synthetic-commerce-v1"
    as_of: Literal["2026-10-01T00:00:00Z"] = "2026-10-01T00:00:00Z"
    order: OrderFacts
    evidence: tuple[OrderEvidence]
    answer: Answer
