"""Versioned authenticated answer boundary, separate from the N06 demo schema."""

from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION: Final = "order-answer-v1"
RULESET_VERSION: Final = "synthetic-delay-v1"
PROMPT_VERSION: Final = "supported-claims-v1"
type ClaimId = Literal[
    "status", "promise", "observation", "determination", "next_step", "limitations"
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Viewer(StrictModel):
    user_id: str
    org_id: str
    role: Literal["service", "analyst", "admin"]


class OrderFacts(StrictModel):
    id: str
    status: Literal["pending", "shipped", "delivered", "cancelled"]
    region: Literal["SG", "MY"]
    currency: Literal["SGD", "MYR"]
    amount: str
    created_at: datetime
    promised_at: datetime
    delivered_at: datetime | None
    cancelled_at: datetime | None


class Evidence(StrictModel):
    evidence_id: str
    document_id: str
    version: int
    citation_location: str
    content: str = Field(max_length=8000)
    content_sha256: str
    source_sha256: str
    title: str
    source_path: str
    source_start_line: int
    source_end_line: int
    region: Literal["SG", "MY"]
    valid_from: datetime
    valid_to: datetime | None


class Finding(StrictModel):
    code: Literal["informational", "follow_up_available", "insufficient_evidence"]
    reason: str
    ruleset_version: Literal["synthetic-delay-v1"]
    elapsed_seconds: int | None
    threshold_seconds: int | None
    citation_ids: list[str]


class NextStep(StrictModel):
    kind: Literal["none", "manual_review", "proposed_follow_up"]
    text: str


class Explanation(StrictModel):
    text: str
    citation_ids: list[str]


class DraftPlan(StrictModel):
    """The model selects supported clauses; it cannot introduce new propositions."""

    claim_order: list[ClaimId] = Field(min_length=5, max_length=6)
    style: Literal["concise", "detailed"]
    citation_ids: list[str] = Field(max_length=6)


class Draft(StrictModel):
    status: Literal[
        "not_requested",
        "not_configured",
        "not_started",
        "skipped",
        "generated",
        "rejected",
        "timeout",
        "unavailable",
    ]
    text: str | None
    citation_ids: list[str]
    model_id: str | None
    prompt_version: Literal["supported-claims-v1"]
    attempts: int = Field(ge=0, le=1)
    elapsed_ms: float = Field(ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost_status: Literal["not_incurred", "unverified"]


class AnswerResponse(StrictModel):
    contract_version: Literal["order-answer-v1"]
    identity: Viewer
    order: OrderFacts
    observed_at: datetime
    finding: Finding
    evidence: list[Evidence] = Field(max_length=6)
    template: Explanation
    model_draft: Draft
    limitations: list[str] = Field(max_length=8)
    next_step: NextStep
    effects_performed: Literal[False]
