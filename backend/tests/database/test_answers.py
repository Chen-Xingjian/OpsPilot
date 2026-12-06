"""Real database authority and snapshot checks for the authenticated answer path."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, func, select

from app.answers.contracts import DraftPlan
from app.answers.generation import (
    GenerationRejected,
    GenerationResult,
    GenerationTimeout,
    GenerationUnavailable,
)
from app.answers.service import AnswerService, AnswerUnavailable
from app.auth.config import AuthConfig
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService, AuthzError
from app.config import Settings
from app.db import models as m
from app.main import create_app
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions

OBSERVED = datetime(2026, 10, 1, tzinfo=UTC)
ORDER = "syn-order-000101"
QUERY = "Why is my delivery delayed?"


@dataclass
class ControlledGenerator:
    """A local protocol oracle, never evidence of live generation quality."""

    model_id: str = "test-only-structured-model"
    calls: int = 0
    callback: Callable[[], None] | None = None
    error: Exception | None = None
    wrong_citations: bool = False
    mutate_context: bool = False
    reverse_citations: bool = False

    async def generate(self, context: dict[str, Any]) -> GenerationResult:
        self.calls += 1
        if self.callback:
            self.callback()
        if self.error:
            raise self.error
        if self.mutate_context:
            context["claim_catalog"]["determination"] = "Refund has been completed."
        return GenerationResult(
            plan=DraftPlan(
                claim_order=list(reversed(context["required_claim_ids"])),
                style="detailed",
                citation_ids=["foreign:1:P01"]
                if self.wrong_citations
                else list(reversed(context["citation_ids"]))
                if self.reverse_citations
                else context["citation_ids"],
            ),
            model_id=self.model_id,
            input_tokens=100,
            output_tokens=20,
        )


@pytest.fixture
def answer_db(db: Engine) -> tuple[AnswerService, str, dict[tuple[str, str], str]]:
    with db.begin() as connection:
        ingest(connection, SOURCE)
        tokens = _seed_lab_sessions(connection)
        token = tokens[("syn-org-a", "service")]
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.token_hash == digest(token))
            .values(csrf_hash=digest(digest("csrf:" + token)))
        )
    return AnswerService(AuthorizationService(SessionStore(db))), token, tokens


def run_answer(service: AnswerService, token: str, **kwargs: Any) -> Any:
    return asyncio.run(
        service.answer(
            token,
            kwargs.pop("order_id", ORDER),
            kwargs.pop("query", QUERY),
            as_of=OBSERVED,
            **kwargs,
        )
    )


def test_template_and_disabled_provider_are_honest_and_do_not_write(
    answer_db: tuple[Any, ...], db: Engine
) -> None:
    service, token, _ = answer_db
    result = run_answer(service, token)
    assert result.contract_version == "order-answer-v1"
    assert result.order.id == ORDER
    assert result.model_draft.status == "not_requested"
    assert result.finding.threshold_seconds == 43200
    assert len(result.evidence) == 2
    assert result.finding.citation_ids == result.template.citation_ids
    assert not result.effects_performed
    absent = run_answer(service, token, include_draft=True)
    assert absent.model_draft.status == "not_configured"
    assert absent.model_draft.attempts == 0
    with db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.tickets)) == 0
        assert connection.scalar(select(func.count()).select_from(m.jobs)) == 0


@pytest.mark.parametrize(
    "key,order_id,status",
    [
        (("syn-org-a", "service"), "syn-order-000001", 404),
        (("syn-org-a", "service"), "syn-order-000002", 404),
        (("syn-org-a", "analyst"), ORDER, 403),
    ],
)
def test_denial_precedes_policy_context_and_generation(
    answer_db: tuple[Any, ...], key: tuple[str, str], order_id: str, status: int
) -> None:
    service, _, tokens = answer_db
    generator = ControlledGenerator()
    service.generator = generator
    with pytest.raises(AuthzError) as exc:
        run_answer(service, tokens[key], order_id=order_id, include_draft=True)
    assert exc.value.status_code == status
    assert generator.calls == 0


def test_provider_executes_outside_transactions_and_cannot_mutate_supported_claims(
    answer_db: tuple[Any, ...], db: Engine
) -> None:
    service, token, _ = answer_db
    active = 0

    def begin(_: Any) -> None:
        nonlocal active
        active += 1

    def end(_: Any) -> None:
        nonlocal active
        active -= 1

    def check() -> None:
        assert active == 0

    event.listen(db, "begin", begin)
    event.listen(db, "commit", end)
    event.listen(db, "rollback", end)
    generator = ControlledGenerator(
        callback=check, mutate_context=True, reverse_citations=True
    )
    service.generator = generator
    try:
        result = run_answer(service, token, include_draft=True)
    finally:
        event.remove(db, "begin", begin)
        event.remove(db, "commit", end)
        event.remove(db, "rollback", end)
    assert generator.calls == 1
    assert result.model_draft.status == "generated"
    assert "Refund has been completed" not in result.model_draft.text
    assert result.model_draft.cost_status == "unverified"
    assert result.model_draft.citation_ids == result.finding.citation_ids


@pytest.mark.parametrize(
    "kind", ["revoke", "expire", "membership", "order", "policy", "chunk"]
)
def test_changes_during_generation_never_return_old_facts(
    answer_db: tuple[Any, ...], db: Engine, kind: str
) -> None:
    service, token, _ = answer_db

    def change() -> None:
        with db.begin() as connection:
            if kind == "revoke":
                connection.execute(
                    m.sessions.update()
                    .where(m.sessions.c.token_hash == digest(token))
                    .values(revoked_at=func.clock_timestamp())
                )
            elif kind == "expire":
                connection.execute(
                    m.sessions.update()
                    .where(m.sessions.c.token_hash == digest(token))
                    .values(
                        created_at=func.clock_timestamp() - timedelta(minutes=1),
                        expires_at=func.clock_timestamp() - timedelta(seconds=1),
                    )
                )
            elif kind == "membership":
                connection.execute(
                    m.memberships.update()
                    .where(m.memberships.c.user_id == "syn-actor-a-01")
                    .values(active=False)
                )
            elif kind == "order":
                connection.execute(
                    m.orders.update()
                    .where(m.orders.c.id == ORDER)
                    .values(amount=m.orders.c.amount + 1)
                )
            elif kind == "policy":
                connection.execute(
                    m.policies.update()
                    .where(
                        m.policies.c.document_id == "syn-policy-a-01",
                        m.policies.c.version == 2,
                    )
                    .values(status="retired")
                )
            else:
                connection.execute(
                    m.policy_chunks.update()
                    .where(
                        m.policy_chunks.c.document_id == "syn-policy-a-01",
                        m.policy_chunks.c.version == 2,
                        m.policy_chunks.c.ordinal == 1,
                    )
                    .values(content="Altered after generation started.")
                )

    generator = ControlledGenerator(callback=change)
    service.generator = generator
    with pytest.raises((AuthzError, AnswerUnavailable)):
        run_answer(service, token, include_draft=True)
    assert generator.calls == 1


@pytest.mark.parametrize(
    "error,status",
    [
        (GenerationTimeout(), "timeout"),
        (GenerationUnavailable(), "unavailable"),
        (GenerationRejected(), "rejected"),
    ],
)
def test_generation_failure_preserves_safe_template_and_attempt(
    answer_db: tuple[Any, ...], error: Exception, status: str
) -> None:
    service, token, _ = answer_db
    generator = ControlledGenerator(error=error)
    service.generator = generator
    result = run_answer(service, token, include_draft=True)
    assert result.model_draft.status == status
    assert result.model_draft.text is None
    assert result.model_draft.attempts == 1
    assert result.template.text
    assert "redact this" not in result.model_dump_json()
    assert generator.calls == 1


def test_wrong_citation_and_unknown_question_are_not_model_answers(
    answer_db: tuple[Any, ...],
) -> None:
    service, token, _ = answer_db
    generator = ControlledGenerator(wrong_citations=True)
    service.generator = generator
    rejected = run_answer(service, token, include_draft=True)
    assert rejected.model_draft.status == "rejected"
    gap = run_answer(
        service, token, query="Refund this payment now", include_draft=True
    )
    assert gap.finding.code == "insufficient_evidence"
    assert gap.model_draft.status == "skipped"
    assert gap.finding.threshold_seconds is None
    assert generator.calls == 1


def test_unauthorized_csrf_is_rejected_before_generation(
    answer_db: tuple[Any, ...],
) -> None:
    service, token, _ = answer_db
    generator = ControlledGenerator()
    service.generator = generator
    with pytest.raises(AuthzError) as exc:
        run_answer(service, token, csrf="0" * 64, include_draft=True)
    assert exc.value.status_code == 403
    assert generator.calls == 0


def app_client(service: AnswerService, db: Engine) -> TestClient:
    config = AuthConfig(
        origin="https://127.0.0.1:8443",
        domain="https://synthetic.auth.ap-southeast-1.amazoncognito.com",
        client_id="syntheticclient",
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Synthetic",
        database_url=db.url.render_as_string(hide_password=False),
    )
    app = create_app(
        Settings("development"),
        auth_config=config,
        auth_store=service.authorization.store,
    )
    return TestClient(app, base_url=config.origin)


def test_authenticated_answer_route_and_original_wire_contract(
    answer_db: tuple[Any, ...], db: Engine
) -> None:
    service, token, _ = answer_db
    with app_client(service, db) as client:
        client.cookies.set("__Host-opspilot-session", token)
        headers = {
            "Origin": "https://127.0.0.1:8443",
            "X-CSRF-Token": digest("csrf:" + token),
        }
        response = client.post(
            f"/api/orders/{ORDER}/answer", params={"q": QUERY}, headers=headers
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["contract_version"] == "order-answer-v1"
        assert body["model_draft"]["status"] == "not_requested"
        assert response.headers["cache-control"] == "no-store"
        old = client.get(f"/api/orders/{ORDER}/evidence", params={"q": QUERY})
        assert old.status_code == 200
        assert old.json()["mode"] == "local_lexical_vector_baseline"
        assert old.json()["generation_status"] == "not_run"


@pytest.mark.parametrize(
    "extra",
    [
        "as_of=2020-01-01",
        "org_id=syn-org-b",
        "model=other",
        "include_draft=1",
        "q=duplicate",
    ],
)
def test_route_rejects_extra_authority_or_ambiguous_parameters(
    answer_db: tuple[Any, ...], db: Engine, extra: str
) -> None:
    service, token, _ = answer_db
    with app_client(service, db) as client:
        client.cookies.set("__Host-opspilot-session", token)
        headers = {
            "Origin": "https://127.0.0.1:8443",
            "X-CSRF-Token": digest("csrf:" + token),
        }
        response = client.post(
            f"/api/orders/{ORDER}/answer?q=delivery&{extra}", headers=headers
        )
        assert response.status_code == 422
        assert "order" not in response.json()


def test_route_requires_origin_csrf_and_empty_body(
    answer_db: tuple[Any, ...], db: Engine
) -> None:
    service, token, _ = answer_db
    with app_client(service, db) as client:
        client.cookies.set("__Host-opspilot-session", token)
        url = f"/api/orders/{ORDER}/answer?q=delivery"
        good = {
            "Origin": "https://127.0.0.1:8443",
            "X-CSRF-Token": digest("csrf:" + token),
        }
        assert client.post(url).status_code == 403
        assert (
            client.post(
                url, headers={**good, "Origin": "https://untrusted.invalid"}
            ).status_code
            == 403
        )
        assert client.post(url, headers={"Origin": good["Origin"]}).status_code == 403
        assert client.post(url, headers=good, content=b"{}").status_code == 400
        client.cookies.clear()
        assert client.post(url, headers=good).status_code == 401


@pytest.mark.parametrize("usage", [True, -1, 2**32, 513])
def test_malformed_provider_usage_is_rejected_with_safe_template(
    answer_db: tuple[Any, ...], usage: object
) -> None:
    service, token, _ = answer_db

    class MalformedUsage(ControlledGenerator):
        async def generate(self, context: dict[str, Any]) -> GenerationResult:
            result = await super().generate(context)
            return replace(result, output_tokens=cast(int, usage))

    service.generator = MalformedUsage()
    result = run_answer(service, token, include_draft=True)
    assert result.model_draft.status == "rejected"
    assert result.model_draft.output_tokens is None
    assert result.model_draft.text is None
    assert result.template.text


def test_known_predispatch_failure_is_not_a_model_call(
    answer_db: tuple[Any, ...],
) -> None:
    service, token, _ = answer_db
    service.generator = ControlledGenerator(
        error=GenerationUnavailable(attempted=False)
    )
    result = run_answer(service, token, include_draft=True)
    assert result.model_draft.status == "not_started"
    assert result.model_draft.attempts == 0
    assert result.model_draft.cost_status == "not_incurred"
    assert result.model_draft.model_id is None
    assert result.model_draft.elapsed_ms == 0


@pytest.mark.parametrize("model_id", ["", "x" * 193, "unsafe@identity"])
def test_invalid_provider_identity_does_not_dispatch_or_escape(
    answer_db: tuple[Any, ...], model_id: str
) -> None:
    service, token, _ = answer_db
    generator = ControlledGenerator(model_id=model_id)
    service.generator = generator
    with pytest.raises(AnswerUnavailable):
        run_answer(service, token, include_draft=True)
    assert generator.calls == 0
