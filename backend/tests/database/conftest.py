"""Real database isolation, never a mocked transaction or SQLite substitute."""

import os
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, text

from app.db.fixtures import import_fixtures
from app.db.migrate import ROOT, local_url, migrate


@pytest.fixture
def empty_db() -> Iterator[Engine]:
    base = local_url(os.environ["OPSPILOT_TEST_DATABASE_URL"])
    name = "opspilot_n07_" + uuid.uuid4().hex
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    engine = create_engine(base.set(database=name))
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def db(empty_db: Engine) -> Engine:
    migrate(empty_db.url.render_as_string(hide_password=False))
    with empty_db.begin() as connection:
        import_fixtures(connection, ROOT / "data/processed/n05")
    return empty_db
