"""A blocked real session row must fail closed and recover after rollback."""

import time
from contextlib import suppress

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.auth.routes import SESSION_COOKIE
from app.config import Settings
from app.db import models as m
from app.main import create_app

from .test_auth_routes import Harness, authenticate
from .test_auth_routes import harness as harness


def test_owned_engine_lock_timeout_returns_private_503_then_recovers(
    harness: Harness,
) -> None:
    # Omit auth_store so the actual application engine configuration is exercised.
    application = create_app(
        Settings(), auth_config=harness.config, auth_provider=harness.provider
    )
    with TestClient(
        application, base_url=harness.config.origin, follow_redirects=False
    ) as client:
        authenticate(client)
        token = client.cookies.get(SESSION_COOKIE)
        assert token is not None
        with harness.store.engine.connect() as blocker:
            transaction = blocker.begin()
            try:
                # Independent safety bound: an implementation regression must fail
                # this test without hanging the entire database suite indefinitely.
                blocker.exec_driver_sql(
                    "SET LOCAL idle_in_transaction_session_timeout = '10000ms'"
                )
                blocker.execute(select(m.sessions.c.id).with_for_update()).all()
                started = time.monotonic()
                denied = client.get("/api/me")
                elapsed = time.monotonic() - started
            finally:
                with suppress(SQLAlchemyError):
                    transaction.rollback()
        assert denied.status_code == 503
        assert elapsed < 8.0
        assert denied.json()["code"] == "authentication_unavailable"
        assert denied.headers["cache-control"] == "no-store"
        assert denied.headers["referrer-policy"] == "no-referrer"
        assert token not in denied.text
        assert "lock timeout" not in denied.text.lower()
        assert "select" not in denied.text.lower()
        recovered = client.get("/api/me")
        assert recovered.status_code == 200
        assert recovered.json()["user_id"] == "auth-user"
