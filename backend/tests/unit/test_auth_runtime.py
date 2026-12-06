"""Owned authentication engines keep secrets private and waits bounded."""

from typing import Any, NoReturn

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL

from app import main
from app.auth.config import AuthConfig
from app.config import Settings


def test_owned_engine_has_bounded_waits_and_disposes_without_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []
    disposed: list[Engine] = []

    def forbidden_connection() -> NoReturn:
        raise AssertionError("Public authentication status must not contact PostgreSQL")

    def factory(url: URL, **kwargs: Any) -> Engine:
        assert url.host == "127.0.0.1"
        captured.append(kwargs.copy())
        # Use a real SQLAlchemy engine, but prohibit all DBAPI connection attempts.
        engine = create_engine(url, **kwargs, creator=forbidden_connection)
        event.listen(engine, "engine_disposed", disposed.append)
        return engine

    monkeypatch.setattr(main, "create_engine", factory)
    configuration = AuthConfig(
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Test",
        client_id="testclient",
        domain="https://test.auth.ap-southeast-1.amazoncognito.com",
        origin="https://app.test",
        database_url="postgresql+psycopg://tester@127.0.0.1/opspilot_n07_unit",
    )
    application = main.create_app(Settings(), auth_config=configuration)
    assert len(captured) == 1
    options = captured[0]
    assert options["hide_parameters"] is True
    assert options["echo"] is False
    assert options["pool_pre_ping"] is True
    assert options["pool_timeout"] == 5
    assert options["connect_args"] == {
        "connect_timeout": 5,
        "hostaddr": "127.0.0.1",
        "options": (
            "-c statement_timeout=5000 -c lock_timeout=2000 "
            "-c idle_in_transaction_session_timeout=10000"
        ),
    }
    with TestClient(application, base_url=configuration.origin) as client:
        assert client.get("/api/auth/status").json() == {"mode": "cognito"}
        assert not disposed
    assert len(disposed) == 1
