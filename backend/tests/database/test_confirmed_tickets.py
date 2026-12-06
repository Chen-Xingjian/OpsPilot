"""Real PostgreSQL action authorization, atomicity, idempotency and fencing."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import IntegrityError

from app.agent.store import RunStore
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService, AuthzError
from app.db import models as m
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions
from app.tickets.contracts import TicketError
from app.tickets.service import TicketService

ORDER = "syn-order-000101"
SUMMARY = "Review the delayed delivery using the cited policy."


@pytest.fixture
def action_db(
    db: Engine,
) -> tuple[RunStore, TicketService, str, str, dict[tuple[str, str], str]]:
    with db.begin() as connection:
        ingest(connection, SOURCE)
        tokens = _seed_lab_sessions(connection)
        token = tokens[("syn-org-a", "service")]
        csrf = digest("csrf:" + token)
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.token_hash == digest(token))
            .values(csrf_hash=digest(csrf))
        )
    runs = RunStore(AuthorizationService(SessionStore(db)))
    return runs, TicketService(runs), token, csrf, tokens


def proposal(action_db: tuple[Any, ...], key: str = "original") -> dict[str, Any]:
    runs, tickets, token, csrf, _ = action_db
    run_id = runs.enqueue(
        token,
        order_id=ORDER,
        query="Why is my delivery delayed?",
        request_key=key,
        csrf=csrf,
    )["run_id"]
    claim = runs.claim("proposal-worker")
    assert claim is not None
    runs.run_claim(claim)
    assert runs.status(token, run_id)["status"] == "waiting_confirmation"
    return dict(
        tickets.draft(
            token, run_id, category="delivery_follow_up", summary=SUMMARY, csrf=csrf
        )
    )


def confirm(
    action_db: tuple[Any, ...], draft: dict[str, Any], **overrides: Any
) -> dict[str, Any]:
    _, tickets, token, csrf, _ = action_db
    args = {
        "draft_id": draft["draft_id"],
        "payload_hash": draft["payload_hash"],
        "credential": draft["confirmation_token"],
        "idempotency_key": "intent-1",
        "csrf": csrf,
        **overrides,
    }
    return dict(tickets.confirm(token, draft["run_id"], **args))


def count(db: Engine, table: Any) -> int:
    with db.connect() as connection:
        return int(connection.scalar(select(func.count()).select_from(table)) or 0)


def expire_claim(db: Engine, job_id: str) -> None:
    with db.begin() as connection:
        connection.execute(
            m.jobs.update()
            .where(m.jobs.c.id == job_id)
            .values(lease_until=func.clock_timestamp() - timedelta(seconds=1))
        )


def test_preview_is_exact_durable_and_never_a_ticket(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    _, tickets, token, _, _ = action_db
    draft = proposal(action_db)
    assert draft["simulation"] is True and draft["status"] == "proposal"
    assert draft["payload"] == {
        "order_id": ORDER,
        "category": "delivery_follow_up",
        "summary": SUMMARY,
    }
    assert draft["evidence"]["ruleset_version"] == "synthetic-delay-v1"
    assert draft["evidence"]["citation_ids"]
    assert count(db, m.tickets) == count(db, m.intents) == count(db, m.results) == 0
    with db.connect() as connection:
        row = connection.execute(select(m.ticket_drafts)).mappings().one()
        assert (
            row["payload"] == draft["payload"] and row["evidence"] == draft["evidence"]
        )
        assert draft["confirmation_token"] not in str(row)
        assert draft["confirmation_token"] not in str(
            connection.execute(select(m.confirmations)).mappings().one()
        )
    assert tickets.action(token, draft["run_id"])["ticket_id"] is None


def test_duplicate_confirmation_and_concurrent_worker_produce_one_atomic_outcome(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    runs, tickets, token, csrf, _ = action_db
    draft = proposal(action_db)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: confirm(action_db, draft), range(2)))
    assert all(r["status"] == "queued" and r["ticket_id"] is None for r in responses)
    assert count(db, m.tickets) == 0 and count(db, m.jobs) == 2
    assert count(db, m.intents) == count(db, m.results) == 1
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(runs.claim, ("effect-a", "effect-b")))
    assert sum(claim is not None for claim in claims) == 1
    claim = next(c for c in claims if c is not None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(runs.advance, (claim, claim)))
    outcome = tickets.action(token, draft["run_id"])
    assert outcome["status"] == "committed" and outcome["ticket_id"]
    assert confirm(action_db, draft) == outcome
    assert runs.cancel(token, draft["run_id"], csrf=csrf)["status"] == "completed"
    assert count(db, m.tickets) == count(db, m.audits) == 1
    with db.connect() as connection:
        result = connection.execute(select(m.results)).mappings().one()
        grant = connection.execute(select(m.confirmations)).mappings().one()
        assert result["status"] == "committed" and grant["consumed_at"] is not None
        assert result["ticket_id"] == outcome["ticket_id"]
        audit = connection.execute(select(m.audits)).mappings().one()
        assert (
            result["audit_event_id"] == audit["id"]
            and audit["details"]["ticket_id"] == outcome["ticket_id"]
        )
        assert (
            connection.scalar(
                select(m.events.c.kind).where(
                    m.events.c.sequence == result["event_sequence"]
                )
            )
            == "action_committed"
        )
        state = connection.scalar(
            select(m.checkpoints.c.state)
            .order_by(m.checkpoints.c.step_key.desc())
            .limit(1)
        )
        assert isinstance(state, dict) and state["effects_performed"] is True
        runtime = connection.execute(select(m.agent_runtime)).mappings().one()
        assert runtime["steps_used"] == 5 and runtime["model_tokens_used"] == 0


@pytest.mark.parametrize(
    "change",
    [{"payload_hash": "0" * 64}, {"credential": "x" * 43}, {"draft_id": "draft-other"}],
)
def test_tampered_grant_is_rejected(
    action_db: tuple[Any, ...], db: Engine, change: dict[str, str]
) -> None:
    draft = proposal(action_db)
    with pytest.raises(TicketError) as error:
        confirm(action_db, draft, **change)
    assert error.value.code == "ACTION_CONFLICT"
    assert count(db, m.intents) == count(db, m.tickets) == 0


def test_changed_draft_requires_new_grant_and_original_is_immutable(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    _, tickets, token, csrf, _ = action_db
    first = proposal(action_db)
    second = tickets.draft(
        token,
        first["run_id"],
        category="delivery_follow_up",
        summary="A different exact summary.",
        csrf=csrf,
    )
    assert first["payload_hash"] != second["payload_hash"]
    with pytest.raises(TicketError):
        confirm(action_db, first)
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(
            m.ticket_drafts.update()
            .where(m.ticket_drafts.c.id == second["draft_id"])
            .values(payload={"summary": "tampered"})
        )
    assert confirm(action_db, second)["status"] == "queued"


@pytest.mark.parametrize("phase", ["before_confirm", "before_worker"])
@pytest.mark.parametrize("change", ["order", "policy", "chunk", "ineligible"])
def test_fresh_material_change_prevents_effect(
    action_db: tuple[Any, ...], db: Engine, phase: str, change: str
) -> None:
    runs, _, _, _, _ = action_db
    draft = proposal(action_db)
    if phase == "before_worker":
        confirm(action_db, draft)
    with db.begin() as connection:
        if change == "order":
            connection.execute(
                m.orders.update()
                .where(m.orders.c.id == ORDER)
                .values(amount=m.orders.c.amount + 1)
            )
        elif change == "ineligible":
            connection.execute(
                m.orders.update()
                .where(m.orders.c.id == ORDER)
                .values(status="delivered", delivered_at=func.clock_timestamp())
            )
        elif change == "policy":
            connection.execute(
                m.policies.update()
                .where(
                    m.policies.c.document_id == "syn-policy-a-01",
                    m.policies.c.version == 2,
                )
                .values(title="Changed material rule")
            )
        else:
            connection.execute(
                m.policy_chunks.update()
                .where(
                    m.policy_chunks.c.document_id == "syn-policy-a-01",
                    m.policy_chunks.c.version == 2,
                )
                .values(content="Changed policy content")
            )
    if phase == "before_confirm":
        with pytest.raises(TicketError):
            confirm(action_db, draft)
    else:
        claim = runs.claim("effect-worker")
        assert claim is not None
        runs.run_claim(claim)
        with db.connect() as connection:
            assert connection.scalar(select(m.runs.c.status)) == "failed"
    assert count(db, m.tickets) == count(db, m.audits) == 0


def test_pending_and_committed_grant_replay_with_different_key_conflicts(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    runs, _, _, _, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    with pytest.raises(TicketError):
        confirm(action_db, draft, idempotency_key="another-key")
    claim = runs.claim("effect-worker")
    assert claim is not None
    runs.run_claim(claim)
    with pytest.raises(TicketError):
        confirm(action_db, draft, idempotency_key="another-key")
    assert count(db, m.tickets) == 1


@pytest.mark.parametrize("phase", ["before_confirm", "before_worker", "after_commit"])
def test_expiry_only_blocks_new_effects(
    action_db: tuple[Any, ...], db: Engine, phase: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.tickets.service as module

    monkeypatch.setattr(module, "GRANT_SECONDS", 1)
    runs, tickets, token, _, _ = action_db
    draft = proposal(action_db)
    if phase != "before_confirm":
        confirm(action_db, draft)
    if phase == "after_commit":
        claim = runs.claim("effect-worker")
        assert claim is not None
        runs.run_claim(claim)
    with db.connect() as connection:
        # Expire naturally; the immutable grant trigger remains enabled.
        connection.execute(
            text(
                "SELECT pg_sleep(GREATEST(EXTRACT(EPOCH FROM "
                "expires_at-clock_timestamp()),0)::double precision+0.03) "
                "FROM confirmations"
            )
        )
    if phase == "before_confirm":
        with pytest.raises(TicketError) as error:
            confirm(action_db, draft)
        assert error.value.status_code == 410
    elif phase == "before_worker":
        claim = runs.claim("effect-worker")
        assert claim is not None
        runs.run_claim(claim)
        assert tickets.action(token, draft["run_id"])["status"] == "failed"
    else:
        assert confirm(action_db, draft)["status"] == "committed"
    assert count(db, m.tickets) == (1 if phase == "after_commit" else 0)


@pytest.mark.parametrize("change", ["new_session", "cross_org", "analyst", "revoked"])
def test_authority_cannot_be_borrowed_for_confirmation(
    action_db: tuple[Any, ...], db: Engine, change: str
) -> None:
    runs, tickets, token, csrf, tokens = action_db
    draft = proposal(action_db)
    other = token
    with db.begin() as connection:
        if change == "new_session":
            row = dict(
                connection.execute(
                    select(m.sessions).where(m.sessions.c.token_hash == digest(token))
                )
                .mappings()
                .one()
            )
            other = "Z" * 43
            row.update(id="new-session", token_hash=digest(other))
            connection.execute(m.sessions.insert().values(**row))
        elif change == "cross_org":
            other = tokens[("syn-org-b", "service")]
        elif change == "analyst":
            connection.execute(
                m.memberships.update()
                .where(
                    m.memberships.c.user_id
                    == select(m.sessions.c.user_id)
                    .where(m.sessions.c.token_hash == digest(token))
                    .scalar_subquery()
                )
                .values(role="analyst")
            )
        else:
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.token_hash == digest(token))
                .values(revoked_at=func.clock_timestamp())
            )
    with pytest.raises(AuthzError):
        tickets.confirm(
            other,
            draft["run_id"],
            draft_id=draft["draft_id"],
            payload_hash=draft["payload_hash"],
            credential=draft["confirmation_token"],
            idempotency_key="denied",
            csrf=csrf,
        )
    with pytest.raises(AuthzError):
        tickets.action(other, draft["run_id"])
    assert count(db, m.tickets) == count(db, m.intents) == 0


def test_revoked_queued_worker_has_no_effect(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    runs, _, token, _, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    with db.begin() as connection:
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.token_hash == digest(token))
            .values(revoked_at=func.clock_timestamp())
        )
    claim = runs.claim("revoked-worker")
    assert claim is not None
    runs.run_claim(claim)
    assert count(db, m.tickets) == count(db, m.audits) == 0
    with db.connect() as connection:
        assert (
            connection.scalar(select(m.agent_runtime.c.failure_code))
            == "AUTH_CONTEXT_EXPIRED"
        )


def test_cancel_before_effect_and_stale_claim_cannot_resurrect(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    runs, tickets, token, csrf, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    old = runs.claim("old-effect")
    assert old is not None
    expire_claim(db, old.job_id)
    fresh = runs.claim("fresh-effect")
    assert fresh is not None and fresh.epoch > old.epoch
    assert not runs.advance(old)
    assert count(db, m.tickets) == 0
    assert runs.cancel(token, draft["run_id"], csrf=csrf)["status"] == "cancelled"
    assert not runs.advance(fresh)
    assert tickets.action(token, draft["run_id"])["status"] == "cancelled"
    with pytest.raises(TicketError):
        confirm(action_db, draft)
    assert count(db, m.tickets) == 0


@pytest.mark.parametrize("phase", ["before_commit", "after_commit"])
def test_transaction_exception_and_disconnected_response_are_recoverable(
    action_db: tuple[Any, ...], db: Engine, phase: str
) -> None:
    runs, tickets, token, _, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    claim = runs.claim("failing-effect")
    assert claim is not None

    def fail(_: Any) -> None:
        raise RuntimeError("Synthetic interruption")

    with pytest.raises(RuntimeError):
        tickets.execute(claim, **{phase: fail})
    assert (
        count(db, m.tickets)
        == count(db, m.audits)
        == (1 if phase == "after_commit" else 0)
    )
    if phase == "before_commit":
        with db.connect() as connection:
            assert connection.scalar(select(m.confirmations.c.consumed_at)) is None
            assert connection.scalar(select(m.results.c.status)) == "pending"
        expire_claim(db, claim.job_id)
        fresh = runs.claim("recover-effect")
        assert fresh is not None
        runs.run_claim(fresh)
    assert confirm(action_db, draft) == tickets.action(token, draft["run_id"])
    assert count(db, m.tickets) == count(db, m.audits) == 1


def test_expiry_during_final_writes_rolls_back_every_effect(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    runs, tickets, _, _, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    claim = runs.claim("short-effect")
    assert claim is not None
    with db.begin() as connection:
        connection.execute(
            m.jobs.update()
            .where(m.jobs.c.id == claim.job_id)
            .values(lease_until=func.clock_timestamp() + timedelta(seconds=0.15))
        )
        connection.execute(
            text(
                "CREATE FUNCTION slow_ticket() RETURNS trigger LANGUAGE plpgsql AS $$ "
                "BEGIN PERFORM pg_sleep(0.2); RETURN NEW; END $$; "
                "CREATE TRIGGER slow_ticket BEFORE INSERT ON tickets "
                "FOR EACH ROW EXECUTE FUNCTION slow_ticket()"
            )
        )
    tickets.execute(claim)
    assert count(db, m.tickets) == count(db, m.audits) == 0
    with db.connect() as connection:
        assert connection.scalar(select(m.results.c.status)) == "pending"
        assert connection.scalar(select(m.confirmations.c.consumed_at)) is None


def test_human_wait_gets_bounded_effect_window_without_resetting_budgets(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    runs, _, _, _, _ = action_db
    draft = proposal(action_db)
    with db.begin() as connection:
        connection.execute(
            m.agent_runtime.update().values(
                deadline=func.clock_timestamp() - timedelta(seconds=1)
            )
        )
    confirm(action_db, draft)
    claim = runs.claim("after-human-wait")
    assert claim is not None
    runs.run_claim(claim)
    assert count(db, m.tickets) == 1
    with db.connect() as connection:
        assert connection.scalar(select(m.agent_runtime.c.steps_used)) == 5


@pytest.mark.parametrize(
    "mutation,code",
    [
        ("steps", "STEP_BUDGET_EXCEEDED"),
        ("units", "TOKEN_BUDGET_EXCEEDED"),
        ("version", "VERSION_CONFLICT"),
    ],
)
def test_resume_does_not_reset_budget_or_version(
    action_db: tuple[Any, ...], db: Engine, mutation: str, code: str
) -> None:
    runs, _, _, _, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    values = (
        {"steps_used": 8}
        if mutation == "steps"
        else {"context_units_used": 32768}
        if mutation == "units"
        else {"graph_version": "other"}
    )
    with db.begin() as connection:
        connection.execute(m.agent_runtime.update().values(**values))
    claim = runs.claim("bounded-effect")
    assert claim is not None
    runs.run_claim(claim)
    assert count(db, m.tickets) == 0
    with db.connect() as connection:
        assert connection.scalar(select(m.agent_runtime.c.failure_code)) == code


def test_effect_commit_serializes_with_current_authority_revocation(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    import threading

    runs, tickets, token, _, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    claim = runs.claim("serialize-effect")
    assert claim is not None
    attempted = threading.Event()
    finished = threading.Event()

    def revoke() -> None:
        attempted.set()
        with db.begin() as connection:
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.token_hash == digest(token))
                .values(revoked_at=func.clock_timestamp())
            )
        finished.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        futures = []

        def before_commit(_: Any) -> None:
            futures.append(pool.submit(revoke))
            assert attempted.wait(1)
            assert not finished.wait(0.05)

        tickets.execute(claim, before_commit=before_commit)
        futures[0].result(timeout=3)
    assert finished.is_set() and count(db, m.tickets) == 1
    with pytest.raises(AuthzError):
        tickets.action(token, draft["run_id"])


def test_cancel_races_effect_and_public_outcome_matches_database(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    runs, tickets, token, csrf, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    claim = runs.claim("race-effect")
    assert claim is not None
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(runs.advance, claim)
        b = pool.submit(runs.cancel, token, draft["run_id"], csrf=csrf)
        a.result()
        cancelled = b.result()
    outcome = tickets.action(token, draft["run_id"])
    if count(db, m.tickets):
        assert count(db, m.tickets) == count(db, m.audits) == 1
        assert outcome["status"] == "committed" and cancelled["status"] == "completed"
    else:
        assert outcome["status"] == "cancelled" and cancelled["status"] == "cancelled"
        assert count(db, m.audits) == 0


def test_owned_order_lock_wait_cannot_outlive_effect_lease(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    import time

    runs, tickets, _, _, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    claim = runs.claim("wait-effect")
    assert claim is not None
    with db.begin() as connection:
        connection.execute(
            m.jobs.update()
            .where(m.jobs.c.id == claim.job_id)
            .values(lease_until=func.clock_timestamp() + timedelta(seconds=0.3))
        )
    with ThreadPoolExecutor(max_workers=1) as pool:
        with db.begin() as locked:
            locked.execute(
                select(m.orders).where(m.orders.c.id == ORDER).with_for_update()
            ).one()
            future = pool.submit(tickets.execute, claim)
            time.sleep(0.4)
            assert not future.done()
        future.result(timeout=3)
    assert count(db, m.tickets) == count(db, m.audits) == 0
    with db.connect() as connection:
        assert connection.scalar(select(m.results.c.status)) == "pending"


def test_same_organization_wrong_actor_cannot_use_grant(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    _, tickets, token, csrf, _ = action_db
    draft = proposal(action_db)
    other = "Y" * 43
    with db.begin() as connection:
        row = dict(
            connection.execute(
                select(m.sessions).where(m.sessions.c.token_hash == digest(token))
            )
            .mappings()
            .one()
        )
        connection.execute(m.users.insert().values(id="same-org-other"))
        connection.execute(
            m.memberships.insert().values(
                user_id="same-org-other", org_id=row["org_id"], role="service"
            )
        )
        row.update(
            id="same-org-session", user_id="same-org-other", token_hash=digest(other)
        )
        connection.execute(m.sessions.insert().values(**row))
    with pytest.raises(AuthzError) as error:
        tickets.confirm(
            other,
            draft["run_id"],
            draft_id=draft["draft_id"],
            payload_hash=draft["payload_hash"],
            credential=draft["confirmation_token"],
            idempotency_key="stolen",
            csrf=csrf,
        )
    assert error.value.status_code == 404 and count(db, m.intents) == 0


def test_new_policy_phantom_is_serialized_after_committed_effect(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    import threading

    runs, tickets, _, _, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    claim = runs.claim("policy-corpus-effect")
    assert claim is not None
    attempted = threading.Event()
    finished = threading.Event()
    with db.connect() as connection:
        row = dict(
            connection.execute(
                select(m.policies).where(
                    m.policies.c.document_id == "syn-policy-a-01",
                    m.policies.c.version == 2,
                )
            )
            .mappings()
            .one()
        )
    row.update(document_id="synthetic-new-policy", version=1)

    def add_policy() -> None:
        attempted.set()
        with db.begin() as connection:
            connection.execute(m.policies.insert().values(**row))
        finished.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        futures = []

        def before_commit(_: Any) -> None:
            futures.append(pool.submit(add_policy))
            assert attempted.wait(1)
            assert not finished.wait(0.05)

        tickets.execute(claim, before_commit=before_commit)
        futures[0].result(timeout=3)
    assert finished.is_set() and count(db, m.tickets) == 1


def test_draft_limit_is_finite_and_preserves_current_approval(
    action_db: tuple[Any, ...], db: Engine
) -> None:
    _, tickets, token, csrf, _ = action_db
    draft = proposal(action_db)
    for _ in range(7):
        draft = tickets.draft(
            token,
            draft["run_id"],
            category="delivery_follow_up",
            summary=SUMMARY,
            csrf=csrf,
        )
    with pytest.raises(TicketError) as error:
        tickets.draft(
            token,
            draft["run_id"],
            category="delivery_follow_up",
            summary=SUMMARY,
            csrf=csrf,
        )
    assert error.value.code == "DRAFT_LIMIT" and count(db, m.ticket_drafts) == 8
    assert confirm(action_db, draft)["status"] == "queued"


def test_effect_execution_deadline_is_finite_even_with_live_grant(
    action_db: tuple[Any, ...], db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    import app.tickets.service as module

    monkeypatch.setattr(module, "EFFECT_SECONDS", 0.05)
    runs, tickets, token, _, _ = action_db
    draft = proposal(action_db)
    confirm(action_db, draft)
    time.sleep(0.06)
    claim = runs.claim("expired-effect-window")
    assert claim is not None
    runs.run_claim(claim)
    assert tickets.action(token, draft["run_id"])["status"] == "failed"
    assert count(db, m.tickets) == 0


@pytest.mark.parametrize("boundary", ["grant", "session"])
def test_expiry_inside_commit_boundary_rolls_back_ticket_and_audit(
    action_db: tuple[Any, ...],
    db: Engine,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
) -> None:
    import time

    import app.tickets.service as module

    runs, tickets, token, _, _ = action_db
    if boundary == "grant":
        monkeypatch.setattr(module, "GRANT_SECONDS", 1)
    else:
        with db.begin() as connection:
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.token_hash == digest(token))
                .values(expires_at=func.clock_timestamp() + timedelta(seconds=1))
            )
    draft = proposal(action_db)
    confirm(action_db, draft)
    claim = runs.claim("final-time-fence")
    assert claim is not None
    tickets.execute(claim, before_commit=lambda _: time.sleep(1.05))
    assert count(db, m.tickets) == count(db, m.audits) == 0
    with db.connect() as connection:
        assert connection.scalar(select(m.results.c.status)) == "pending"
        assert connection.scalar(select(m.confirmations.c.consumed_at)) is None


def test_scheduled_policy_activation_inside_final_snapshot_cannot_commit(
    action_db: tuple[Any, ...], db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs, tickets, _, _, _ = action_db
    with db.begin() as connection:
        row = dict(
            connection.execute(
                select(m.policies).where(
                    m.policies.c.document_id == "syn-policy-a-01",
                    m.policies.c.version == 2,
                )
            )
            .mappings()
            .one()
        )
        boundary = connection.scalar(
            select(func.clock_timestamp() + timedelta(seconds=2))
        )
        row.update(
            document_id="synthetic-scheduled-policy", version=1, valid_from=boundary
        )
        connection.execute(m.policies.insert().values(**row))
    draft = proposal(action_db)
    confirm(action_db, draft)
    original = runs.answers.snapshot_for_identity
    calls = 0

    def delayed_final_snapshot(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        snapshot = original(*args, **kwargs)
        if calls == 2:
            args[0].execute(
                text(
                    "SELECT pg_sleep(GREATEST(EXTRACT(EPOCH FROM "
                    "CAST(:boundary AS timestamptz)-clock_timestamp()),0)"
                    "::double precision+0.03)"
                ),
                {"boundary": boundary},
            )
        return snapshot

    monkeypatch.setattr(runs.answers, "snapshot_for_identity", delayed_final_snapshot)
    claim = runs.claim("policy-time-fence")
    assert claim is not None
    tickets.execute(claim)
    assert calls == 2
    assert count(db, m.tickets) == count(db, m.audits) == 0
    with db.connect() as connection:
        assert connection.scalar(select(m.results.c.status)) == "pending"
        assert connection.scalar(select(m.confirmations.c.consumed_at)) is None
