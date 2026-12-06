"""Real PostgreSQL ownership, provenance and transactional effect checks."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from typing import Any

import pytest
from psycopg.errors import UniqueViolation
from sqlalchemy import Connection, Engine, select, text
from sqlalchemy.exc import IntegrityError

from app.db import models as m
from app.db.fixtures import import_fixtures
from app.db.migrate import ROOT

NOW = datetime(2026, 10, 13, tzinfo=UTC)
SCOPE = {"org_id": "syn-org-a", "user_id": "syn-actor-a-05"}


def prepare(connection: Connection) -> None:
    connection.execute(
        m.sessions.insert(),
        {
            "id": "session",
            **SCOPE,
            "token_hash": "a" * 64,
            "created_at": NOW,
            "expires_at": NOW + timedelta(hours=1),
        },
    )
    connection.execute(
        m.runs.insert(),
        {
            "id": "run",
            **SCOPE,
            "session_id": "session",
            "workflow": "order_support",
            "status": "waiting_confirmation",
            "request_key": "request",
            "input_hash": "b" * 64,
            "created_at": NOW,
        },
    )
    connection.execute(
        m.confirmations.insert(),
        {
            "id": "grant",
            **SCOPE,
            "run_id": "run",
            "action": "create_mock_ticket",
            "payload_hash": "c" * 64,
            "credential_hash": "d" * 64,
            "created_at": NOW,
            "expires_at": NOW + timedelta(minutes=10),
        },
    )
    connection.execute(
        m.intents.insert(),
        {
            "confirmation_id": "grant",
            **SCOPE,
            "run_id": "run",
            "action": "create_mock_ticket",
            "payload_hash": "c" * 64,
            "idempotency_key": "resume",
            "created_at": NOW,
        },
    )
    connection.execute(
        m.results.insert(),
        {"confirmation_id": "grant", **SCOPE, "run_id": "run", "status": "pending"},
    )


def effect(connection: Connection, *, fail: bool = False, attempt: int = 0) -> None:
    ticket_id = f"ticket-{attempt}"
    audit_id = f"audit-{attempt}"
    event_sequence = attempt + 1
    connection.execute(
        m.tickets.insert(),
        {
            "id": ticket_id,
            **SCOPE,
            "run_id": "run",
            "confirmation_id": "grant",
            "order_id": "syn-order-000001",
            "category": "delivery_delay",
            "created_at": NOW,
        },
    )
    if fail:
        raise RuntimeError("Injected failure between ticket and audit")
    connection.execute(
        m.audits.insert(),
        {
            "id": audit_id,
            **SCOPE,
            "run_id": "run",
            "confirmation_id": "grant",
            "kind": "mock_ticket_created",
            "details": {},
            "created_at": NOW,
        },
    )
    connection.execute(
        m.events.insert(),
        {
            "run_id": "run",
            "sequence": event_sequence,
            **SCOPE,
            "kind": "action_committed",
            "payload": {},
            "created_at": NOW,
        },
    )
    connection.execute(
        m.results.update()
        .where(m.results.c.confirmation_id == "grant")
        .values(
            status="committed",
            ticket_id=ticket_id,
            audit_event_id=audit_id,
            event_sequence=event_sequence,
        )
    )
    connection.execute(
        m.confirmations.update()
        .where(m.confirmations.c.id == "grant")
        .values(consumed_at=NOW + timedelta(seconds=1))
    )


def test_import_provenance_and_duplicate_atomicity(db: Engine) -> None:
    with db.connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM users WHERE identity_subject IS NOT NULL")
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM historical_tickets WHERE "
                    "source_kind='synthetic_history'"
                )
            ).scalar_one()
            == 1000
        )
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM policy_versions WHERE source_sha256 "
                    "LIKE 'sha256:%' AND source_import_id IS NOT NULL"
                )
            ).scalar_one()
            == 28
        )
    with pytest.raises(IntegrityError), db.begin() as connection:
        import_fixtures(connection, ROOT / "data/processed/n05")
    with db.connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM fixture_imports")
            ).scalar_one()
            == 1
        )
        assert (
            connection.execute(text("SELECT count(*) FROM orders")).scalar_one() == 5000
        )


@pytest.mark.parametrize(
    "change",
    [
        {"user_id": "syn-actor-b-05", "org_id": "syn-org-b"},
        {"user_id": "syn-actor-a-06"},
        {"source_kind": "confirmed_action"},
    ],
)
def test_historical_scope_and_kind(db: Engine, change: dict[str, str]) -> None:
    with db.connect() as connection:
        record = dict(
            connection.execute(select(m.historical_tickets).limit(1)).mappings().one()
        )
    record.update(id="bad-history", **change)
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(m.historical_tickets.insert(), record)


@pytest.mark.parametrize(
    "change", [{"currency": "MYR"}, {"amount": -1}, {"status": "delivered"}]
)
def test_order_constraints(db: Engine, change: dict[str, Any]) -> None:
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(
            m.orders.update()
            .where(m.orders.c.id == "syn-order-000001")
            .values(**change)
        )


def test_policy_overlap_rejected(db: Engine) -> None:
    with db.connect() as connection:
        record = dict(connection.execute(select(m.policies).limit(1)).mappings().one())
    record["version"] = 99
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(m.policies.insert(), record)


def test_effect_failure_rolls_back_then_commits(db: Engine) -> None:
    with db.begin() as connection:
        prepare(connection)
    with pytest.raises(RuntimeError), db.begin() as connection:
        effect(connection, fail=True)
    with db.connect() as connection:
        assert (
            connection.execute(text("SELECT count(*) FROM tickets")).scalar_one() == 0
        )
        assert (
            connection.execute(
                text("SELECT consumed_at FROM confirmations")
            ).scalar_one()
            is None
        )
        assert (
            connection.execute(text("SELECT status FROM action_results")).scalar_one()
            == "pending"
        )
    with db.begin() as connection:
        effect(connection)
    with db.connect() as connection:
        assert (
            connection.execute(text("SELECT count(*) FROM tickets")).scalar_one() == 1
        )
        assert (
            connection.execute(text("SELECT status FROM action_results")).scalar_one()
            == "committed"
        )
    with pytest.raises(IntegrityError), db.begin() as connection:
        effect(connection)
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(m.confirmations.update().values(consumed_at=None))


@pytest.mark.parametrize("incomplete", ["consume", "ticket"])
def test_incomplete_effect_rejected_at_commit(db: Engine, incomplete: str) -> None:
    with db.begin() as connection:
        prepare(connection)
    with pytest.raises(IntegrityError), db.begin() as connection:
        if incomplete == "consume":
            connection.execute(
                m.confirmations.update().values(consumed_at=NOW + timedelta(seconds=1))
            )
        else:
            connection.execute(
                m.tickets.insert(),
                {
                    "id": "ticket",
                    **SCOPE,
                    "run_id": "run",
                    "confirmation_id": "grant",
                    "order_id": "syn-order-000001",
                    "category": "delivery_delay",
                    "created_at": NOW,
                },
            )


def test_concurrent_duplicate_effect_has_one_commit(db: Engine) -> None:
    with db.begin() as connection:
        prepare(connection)

    start = Barrier(2)

    def attempt(index: int) -> str:
        start.wait(timeout=10)
        try:
            with db.begin() as connection:
                effect(connection, attempt=index)
            return "committed"
        except IntegrityError as error:
            assert isinstance(error.orig, UniqueViolation)
            assert error.orig.diag.constraint_name == "uq_tickets_confirmation_id"
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, range(2)))
    assert sorted(outcomes) == ["committed", "rejected"]
    with db.connect() as connection:
        for table in ("tickets", "audit_events", "run_events"):
            assert (
                connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
                == 1
            )


def test_grant_payload_and_resume_key_are_bound(db: Engine) -> None:
    with db.begin() as connection:
        prepare(connection)
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(m.intents.update().values(idempotency_key="changed"))
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(m.confirmations.update().values(payload_hash="e" * 64))
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(
            m.jobs.insert(),
            {
                "id": "job",
                **SCOPE,
                "user_id": "syn-actor-a-06",
                "run_id": "run",
                "confirmation_id": "grant",
                "status": "queued",
                "created_at": NOW,
            },
        )


def test_reused_key_on_different_grant_rejected(db: Engine) -> None:
    with db.begin() as connection:
        prepare(connection)
        grant = dict(connection.execute(select(m.confirmations)).mappings().one())
        grant.update(id="grant2", credential_hash="e" * 64)
        connection.execute(m.confirmations.insert(), grant)
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(
            m.intents.insert(),
            {
                "confirmation_id": "grant2",
                **SCOPE,
                "run_id": "run",
                "action": "create_mock_ticket",
                "payload_hash": "c" * 64,
                "idempotency_key": "resume",
                "created_at": NOW,
            },
        )
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(
            m.intents.insert(),
            {
                "confirmation_id": "grant2",
                **SCOPE,
                "run_id": "run",
                "action": "create_mock_ticket",
                "payload_hash": "f" * 64,
                "idempotency_key": "new",
                "created_at": NOW,
            },
        )


def test_expired_consumption_and_invalid_lease(db: Engine) -> None:
    with db.begin() as connection:
        prepare(connection)
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(
            m.confirmations.update().values(consumed_at=NOW + timedelta(hours=1))
        )
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(
            m.jobs.insert(),
            {
                "id": "job",
                **SCOPE,
                "run_id": "run",
                "status": "leased",
                "created_at": NOW,
            },
        )


def test_import_midway_failure_leaves_no_partial_batch(empty_db: Engine) -> None:
    from app.db.migrate import migrate

    migrate(empty_db.url.render_as_string(hide_password=False))
    with empty_db.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE policy_versions ADD CONSTRAINT injected_failure "
                "CHECK (version < 0)"
            )
        )
    with pytest.raises(IntegrityError), empty_db.begin() as connection:
        import_fixtures(connection, ROOT / "data/processed/n05")
    with empty_db.connect() as connection:
        for table in (
            "fixture_imports",
            "organizations",
            "users",
            "orders",
            "policy_versions",
        ):
            assert (
                connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
                == 0
            )


def test_policy_and_history_mapping_matches_frozen_source(db: Engine) -> None:
    directory = ROOT / "data/processed/n05"
    policies = [
        json.loads(line)
        for line in (directory / "policies.jsonl").read_text().splitlines()
    ]
    history = [
        json.loads(line)
        for line in (directory / "tickets.jsonl").read_text().splitlines()
    ]
    with db.connect() as connection:
        stored_policies = {
            (row.document_id, row.version): row
            for row in connection.execute(select(m.policies))
        }
        for source in policies:
            row = stored_policies[source["document_id"], source["version"]]
            assert (
                row.org_id,
                row.region,
                row.acl_roles,
                row.source_path,
                row.source_sha256,
            ) == (
                source["org_id"],
                source["region"],
                source["acl_roles"],
                source["source_path"],
                source["source_sha256"],
            )
            assert row.valid_from == datetime.fromisoformat(source["valid_from"])
            assert row.valid_to == (
                datetime.fromisoformat(source["valid_to"])
                if source["valid_to"]
                else None
            )
        stored_history = {
            row.id: row for row in connection.execute(select(m.historical_tickets))
        }
        for source in history:
            row = stored_history[source["ticket_id"]]
            assert (row.org_id, row.user_id, row.order_id, row.source_kind) == (
                source["org_id"],
                source["actor_id"],
                source["order_id"],
                "synthetic_history",
            )
        batches = set(connection.execute(select(m.imports.c.id)).scalars())
        assert len(batches) == 1
        assert {row.source_import_id for row in stored_history.values()} == batches
        assert {row.source_import_id for row in stored_policies.values()} == batches
