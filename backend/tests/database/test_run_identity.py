"""Originating authorization and request identity survive status transitions."""

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, select
from sqlalchemy.exc import IntegrityError

from app.db import models as m
from app.db.fixtures import import_fixtures
from app.db.migrate import ROOT, current, migrate

from .test_integrity import NOW, SCOPE, prepare


def second_session(connection: Connection) -> None:
    connection.execute(
        m.sessions.insert(),
        {
            "id": "session2",
            **SCOPE,
            "token_hash": "e" * 64,
            "created_at": NOW,
            "expires_at": NOW + timedelta(hours=1),
        },
    )


def test_originating_session_binding_is_immutable(db: Engine) -> None:
    with db.begin() as connection:
        prepare(connection)
        second_session(connection)
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.id == "session")
            .values(revoked_at=NOW + timedelta(seconds=1))
        )
    with (
        pytest.raises(IntegrityError, match="Run identity is immutable"),
        db.begin() as connection,
    ):
        connection.execute(
            m.runs.update().where(m.runs.c.id == "run").values(session_id="session2")
        )
    with db.connect() as connection:
        assert connection.execute(select(m.runs.c.session_id)).scalar_one() == "session"


@pytest.mark.parametrize(
    "change",
    [
        {"id": "run2"},
        {"org_id": "syn-org-b"},
        {"user_id": "syn-actor-a-06"},
        {"workflow": "service_analysis"},
        {"request_key": "changed-request"},
        {"input_hash": "f" * 64},
        {"created_at": NOW + timedelta(seconds=1)},
    ],
)
def test_request_identity_is_immutable(db: Engine, change: dict[str, Any]) -> None:
    with db.begin() as connection:
        prepare(connection)
    with (
        pytest.raises(IntegrityError, match="Run identity is immutable"),
        db.begin() as connection,
    ):
        connection.execute(m.runs.update().where(m.runs.c.id == "run").values(**change))


def test_run_status_remains_mutable(db: Engine) -> None:
    with db.begin() as connection:
        prepare(connection)
        connection.execute(
            m.runs.update().where(m.runs.c.id == "run").values(status="queued")
        )
        connection.execute(
            m.runs.update().where(m.runs.c.id == "run").values(status="running")
        )
    with db.connect() as connection:
        assert connection.execute(select(m.runs.c.status)).scalar_one() == "running"


def test_populated_0002_upgrade_and_identity_downgrade(empty_db: Engine) -> None:
    url = empty_db.url.render_as_string(hide_password=False)
    migrate(url, "0002_workflow")
    with empty_db.begin() as connection:
        import_fixtures(connection, ROOT / "data/processed/n05")
        prepare(connection)
        second_session(connection)
        before_run = dict(connection.execute(select(m.runs)).mappings().one())
        before_grant = dict(
            connection.execute(select(m.confirmations)).mappings().one()
        )
    migrate(url)
    with empty_db.connect() as connection:
        assert current(connection) == "0009_operational_metrics"
        assert dict(connection.execute(select(m.runs)).mappings().one()) == before_run
        assert (
            dict(connection.execute(select(m.confirmations)).mappings().one())
            == before_grant
        )
    with (
        pytest.raises(IntegrityError, match="Run identity is immutable"),
        empty_db.begin() as connection,
    ):
        connection.execute(m.runs.update().values(session_id="session2"))
    migrate(url, "0002_workflow", downgrade=True)
    with empty_db.begin() as connection:
        assert current(connection) == "0002_workflow"
        connection.execute(m.runs.update().values(session_id="session2"))
        assert (
            connection.execute(select(m.runs.c.session_id)).scalar_one() == "session2"
        )
    migrate(url)
    with (
        pytest.raises(IntegrityError, match="Run identity is immutable"),
        empty_db.begin() as connection,
    ):
        connection.execute(m.runs.update().values(session_id="session"))
