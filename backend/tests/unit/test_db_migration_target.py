"""Connection options must retain the validated local destination."""

from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.engine import URL

from app.db import migrate as migration


def test_migration_pins_actual_libpq_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PGHOSTADDR", "192.0.2.1")

    class CapturedConnection(Exception):
        pass

    def capture(url: URL, **kwargs: Any) -> Engine:
        assert url.host == "127.0.0.1"
        assert kwargs["connect_args"]["hostaddr"] == "127.0.0.1"
        raise CapturedConnection

    monkeypatch.setattr(migration, "create_engine", capture)
    with pytest.raises(CapturedConnection):
        migration.migrate(
            "postgresql+psycopg://tester@127.0.0.1:55432/opspilot_n07_test"
        )
