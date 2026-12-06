"""Executable empty, prior-data, failure, and concurrent migration contracts."""

import os
import subprocess
import sys

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, Engine, inspect, text
from sqlalchemy.exc import ProgrammingError

from app.db.fixtures import import_fixtures
from app.db.migrate import ROOT, current, local_url, migrate
from app.db.models import BUSINESS_TABLES, metadata


def test_empty_repeat_and_metadata(empty_db: Engine) -> None:
    url = empty_db.url.render_as_string(hide_password=False)
    migrate(url)
    migrate(url)
    with empty_db.connect() as connection:
        assert current(connection) == "0009_operational_metrics"
        assert set(inspect(connection).get_table_names()) == set(metadata.tables) | {
            "alembic_version"
        }
        assert compare_metadata(MigrationContext.configure(connection), metadata) == []


def foundation_rows(connection: Connection) -> dict[str, list[str]]:
    return {
        table: list(
            connection.execute(
                text(
                    f"SELECT row_to_json(record)::text AS value FROM {table} record "
                    "ORDER BY value"
                )
            ).scalars()
        )
        for table in BUSINESS_TABLES
    }


def test_prior_data_upgrade_and_local_downgrade(empty_db: Engine) -> None:
    url = empty_db.url.render_as_string(hide_password=False)
    migrate(url, "0001_business")
    with empty_db.begin() as connection:
        counts = import_fixtures(connection, ROOT / "data/processed/n05")
        before = foundation_rows(connection)
    assert counts == {"orders": 5000, "policy_versions": 28, "historical_tickets": 1000}
    migrate(url)
    with empty_db.connect() as connection:
        assert foundation_rows(connection) == before
        assert (
            connection.execute(text("SELECT count(*) FROM tickets")).scalar_one() == 0
        )
        assert (
            connection.execute(text("SELECT count(*) FROM confirmations")).scalar_one()
            == 0
        )
    migrate(url, "0001_business", downgrade=True)
    with empty_db.connect() as connection:
        assert set(inspect(connection).get_table_names()) == set(BUSINESS_TABLES) | {
            "alembic_version"
        }
        assert foundation_rows(connection) == before
    migrate(url)
    with empty_db.connect() as connection:
        assert foundation_rows(connection) == before
    migrate(url, "base", downgrade=True)
    assert inspect(empty_db).get_table_names() == ["alembic_version"]


def test_failed_ddl_rolls_back_whole_revision(empty_db: Engine) -> None:
    url = empty_db.url.render_as_string(hide_password=False)
    migrate(url, "0001_business")
    with empty_db.begin() as connection:
        connection.execute(text("CREATE TABLE tickets (sentinel integer)"))
    with pytest.raises(ProgrammingError):
        migrate(url)
    with empty_db.connect() as connection:
        assert current(connection) == "0001_business"
        assert set(inspect(connection).get_table_names()) == set(BUSINESS_TABLES) | {
            "alembic_version",
            "tickets",
        }


def test_two_migration_processes_serialize(empty_db: Engine) -> None:
    env = {
        **os.environ,
        "OPSPILOT_DATABASE_URL": empty_db.url.render_as_string(hide_password=False),
    }
    processes = [
        subprocess.Popen(
            [sys.executable, "-m", "app.db.migrate", "upgrade", "head"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    try:
        for process in processes:
            output, error = process.communicate(timeout=30)
            assert process.returncode == 0, (output, error)
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait()
    with empty_db.connect() as connection:
        assert current(connection) == "0009_operational_metrics"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://localhost/opspilot_n07_test",
        "postgresql+psycopg://127.0.0.1/production",
        "postgresql+psycopg://127.0.0.1/opspilot_n07_test?host=remote",
        "postgresql://127.0.0.1/opspilot_n07_test",
    ],
)
def test_target_guard(url: str) -> None:
    with pytest.raises(ValueError):
        local_url(url)


def test_ambient_hostaddr_cannot_redirect_migration(
    empty_db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as environment:
        environment.setenv("PGHOSTADDR", "192.0.2.1")
        migrate(empty_db.url.render_as_string(hide_password=False))
    with empty_db.connect() as connection:
        assert current(connection) == "0009_operational_metrics"
