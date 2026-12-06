"""No network, model credentials, user prompt, policy inference or side effects."""

from typing import Protocol

from app.orders.contracts import Answer, OrderEvidence


class AnswerAdapter(Protocol):
    def answer(self, evidence: OrderEvidence) -> object:
        """Return untrusted answer output for the service to validate."""
        ...


def expected_summary(evidence: OrderEvidence) -> str:
    facts = evidence.facts
    delivery = facts.delivered_at or "not recorded"
    cancellation = facts.cancelled_at or "not recorded"
    return (
        "Synthetic fixture. Deterministic fake-model answer. "
        f"Order {facts.order_id} is {facts.status} as of {evidence.as_of}. "
        f"Amount: {facts.amount} {facts.currency}. Region: {facts.region}. "
        f"Created: {facts.created_at}. Promised: {facts.promised_at}. "
        f"Delivered: {delivery}. Cancelled: {cancellation}. "
        "This summary reports fixture facts only; no action was performed."
    )


class FakeModel:
    def answer(self, evidence: OrderEvidence) -> Answer:
        return Answer(
            text=expected_summary(evidence),
            evidence_ids=(evidence.evidence_id,),
        )


def validated_answer(adapter: AnswerAdapter, evidence: OrderEvidence) -> Answer:
    """Require current citations and exact fact-only text in this fake slice."""
    answer = Answer.model_validate(adapter.answer(evidence))
    if answer.evidence_ids != (evidence.evidence_id,):
        raise ValueError("Answer citation is not the authorized evidence")
    if answer.text != expected_summary(evidence):
        raise ValueError("Fake answer does not match the authorized fixture facts")
    return answer
