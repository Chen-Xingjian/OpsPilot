"""Session and callback decisions exercised against separate PostgreSQL connections."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import Engine, create_engine, func, inspect, select
from sqlalchemy.exc import IntegrityError

from app.auth.store import SessionStore, digest
from app.db import models as m
from app.db.migrate import current, migrate

SUBJECT = "trusted-cognito-subject"
USER_ID = "syn-actor-a-05"
ORG_ID = "syn-org-a"
TOKEN = "session-token-not-a-provider-token"
CSRF = "csrf-proof"
VERIFIER = "verifier-" + "x" * 50


@pytest.fixture
def store(db: Engine) -> SessionStore:
    with db.begin() as connection:
        connection.execute(
            m.users.update()
            .where(m.users.c.id == USER_ID)
            .values(identity_subject=SUBJECT)
        )
    return SessionStore(db)


def expires() -> datetime:
    return datetime.now(UTC) + timedelta(hours=1)


def login(store: SessionStore, token: str = TOKEN, csrf: str = CSRF) -> str:
    identity = store.create_session(SUBJECT, token, csrf, expires(), 1800)
    assert identity is not None
    return identity.session_id


def test_login_binding_expiry_and_single_use(store: SessionStore) -> None:
    store.begin_login("state", "browser", "nonce", VERIFIER)
    assert store.consume_login("wrong", "browser") is None
    assert store.consume_login("state", "wrong") is None
    result = store.consume_login("state", "browser")
    assert result is not None
    assert result.verifier == VERIFIER and result.nonce_hash == digest("nonce")
    assert store.consume_login("state", "browser") is None
    store.begin_login("old", "browser", "nonce", VERIFIER)
    with store.engine.begin() as connection:
        connection.execute(
            m.login_attempts.update().values(
                created_at=func.clock_timestamp() - timedelta(minutes=10),
                expires_at=func.clock_timestamp() - timedelta(minutes=6),
            )
        )
    assert store.consume_login("old", "browser") is None
    store.begin_login("fresh", "browser", "nonce", VERIFIER)
    with store.engine.connect() as connection:
        assert (
            connection.scalar(select(func.count()).select_from(m.login_attempts)) == 1
        )
        row = connection.execute(select(m.login_attempts)).mappings().one()
        assert row["expires_at"] - row["created_at"] == timedelta(minutes=5)
        assert row["state_hash"] == digest("fresh")
        assert row["binding_hash"] == digest("browser")


def test_concurrent_callback_can_only_be_consumed_once(store: SessionStore) -> None:
    store.begin_login("state", "browser", "nonce", VERIFIER)
    barrier = Barrier(2)

    def consume() -> bool:
        barrier.wait(timeout=5)
        return SessionStore(store.engine).consume_login("state", "browser") is not None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: consume(), range(2)))
    assert sorted(results) == [False, True]


def test_session_shared_across_engines_and_logout_requires_csrf(
    store: SessionStore,
) -> None:
    identity = store.create_session(SUBJECT, TOKEN, CSRF, expires(), 1800)
    assert identity is not None
    second_engine = create_engine(store.engine.url)
    try:
        second = SessionStore(second_engine)
        assert second.lookup(TOKEN) == identity
        assert second.lookup("wrong") is None
        assert not second.revoke(TOKEN, "wrong")
        assert store.lookup(TOKEN) == identity
        assert second.revoke(TOKEN, CSRF)
        assert store.lookup(TOKEN) is None
        assert not second.revoke(TOKEN, CSRF)
    finally:
        second_engine.dispose()
    with store.engine.connect() as connection:
        row = connection.execute(select(m.sessions)).mappings().one()
        assert row["token_hash"] == digest(TOKEN)
        assert row["csrf_hash"] == digest(CSRF)
        assert TOKEN not in str(dict(row)) and CSRF not in str(dict(row))
        assert row["revoked_at"] is not None


def test_unmapped_inactive_and_ambiguous_identities_are_denied(
    store: SessionStore,
) -> None:
    assert store.create_session("unmapped", TOKEN, CSRF, expires(), 1800) is None
    with store.engine.begin() as connection:
        connection.execute(
            m.memberships.update()
            .where(m.memberships.c.user_id == USER_ID)
            .values(active=False)
        )
    assert store.create_session(SUBJECT, TOKEN, CSRF, expires(), 1800) is None
    with store.engine.begin() as connection:
        connection.execute(
            m.memberships.update()
            .where(m.memberships.c.user_id == USER_ID)
            .values(active=True)
        )
        connection.execute(
            m.memberships.insert().values(
                org_id="syn-org-b", user_id=USER_ID, role="admin"
            )
        )
    assert store.create_session(SUBJECT, TOKEN, CSRF, expires(), 1800) is None
    with store.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.sessions)) == 0


@pytest.mark.parametrize("change", ["inactive", "ambiguous", "role"])
def test_current_membership_is_rechecked(store: SessionStore, change: str) -> None:
    login(store)
    with store.engine.begin() as connection:
        if change == "ambiguous":
            connection.execute(
                m.memberships.insert().values(
                    org_id="syn-org-b", user_id=USER_ID, role="admin"
                )
            )
        else:
            connection.execute(
                m.memberships.update()
                .where(m.memberships.c.user_id == USER_ID)
                .values(
                    **({"active": False} if change == "inactive" else {"role": "admin"})
                )
            )
    identity = store.lookup(TOKEN)
    if change == "role":
        assert identity is not None and identity.role == "admin"
    else:
        assert identity is None
        assert not store.revoke(TOKEN, CSRF)


def test_expiry_is_bounded_by_database_time_and_identity_expiry(
    store: SessionStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The session contract uses database time; the Docker and host clocks may differ.
    with store.engine.connect() as connection:
        database_now: datetime = connection.execute(
            select(func.clock_timestamp())
        ).scalar_one()
    soon = database_now + timedelta(seconds=90)
    identity = store.create_session(SUBJECT, TOKEN, CSRF, soon, 1800)
    assert identity is not None and identity.expires_at == soon
    with store.engine.begin() as connection:
        row = connection.execute(select(m.sessions)).mappings().one()
        assert row["expires_at"] - row["created_at"] <= timedelta(seconds=90)
        connection.execute(
            m.sessions.update().values(
                created_at=func.clock_timestamp() - timedelta(minutes=3),
                expires_at=func.clock_timestamp() - timedelta(minutes=1),
            )
        )
    assert store.lookup(TOKEN) is None
    assert not store.revoke(TOKEN, CSRF)
    with store.engine.connect() as connection:
        database_past: datetime = connection.execute(
            select(func.clock_timestamp() - timedelta(seconds=1))
        ).scalar_one()
    assert store.create_session(SUBJECT, "new", CSRF, database_past, 1800) is None

    # Freeze only this equality subcase; the past/future cases use real DB time.
    boundary = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
    with monkeypatch.context() as fixed_clock:
        fixed_clock.setattr("app.auth.store._now", lambda _: boundary)
        assert store.create_session(SUBJECT, "boundary", CSRF, boundary, 1800) is None
    with store.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.sessions)) == 1

    identity = store.create_session(
        SUBJECT, "fresh", CSRF, database_now + timedelta(hours=1), 60
    )
    assert identity is not None
    with store.engine.connect() as connection:
        row = (
            connection.execute(
                select(m.sessions).where(m.sessions.c.id == identity.session_id)
            )
            .mappings()
            .one()
        )
        assert row["expires_at"] - row["created_at"] == timedelta(seconds=60)


def test_rotation_replaces_old_session_atomically(store: SessionStore) -> None:
    old_id = login(store)
    rotated = store.create_session(
        SUBJECT, "replacement", "new-csrf", expires(), 1800, previous_token=TOKEN
    )
    assert rotated is not None and rotated.session_id != old_id
    assert store.lookup(TOKEN) is None
    assert store.lookup("replacement") == rotated
    assert not store.revoke("replacement", CSRF)
    assert store.revoke("replacement", "new-csrf")


def test_failed_rotation_preserves_previous_session(store: SessionStore) -> None:
    login(store)
    login(store, "occupied", "other-csrf")
    with pytest.raises(IntegrityError):
        store.create_session(
            SUBJECT, "occupied", "new-csrf", expires(), 1800, previous_token=TOKEN
        )
    assert store.lookup(TOKEN) is not None
    assert (
        store.create_session(
            "unmapped", "unused", CSRF, expires(), 1800, previous_token=TOKEN
        )
        is None
    )
    assert store.lookup(TOKEN) is not None


def test_legacy_session_without_csrf_is_not_authentication(store: SessionStore) -> None:
    login(store)
    with store.engine.begin() as connection:
        connection.execute(m.sessions.update().values(csrf_hash=None))
    assert store.lookup(TOKEN) is None
    assert not store.revoke(TOKEN, CSRF)


def test_concurrent_logout_returns_one_success(store: SessionStore) -> None:
    login(store)
    barrier = Barrier(2)

    def logout() -> bool:
        barrier.wait(timeout=5)
        return SessionStore(store.engine).revoke(TOKEN, CSRF)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: logout(), range(2)))
    assert sorted(results) == [False, True]


def test_additive_auth_migration_preserves_legacy_sessions(empty_db: Engine) -> None:
    url = empty_db.url.render_as_string(hide_password=False)
    migrate(url, "0003_run_identity")
    with empty_db.begin() as connection:
        connection.execute(m.organizations.insert().values(id=ORG_ID))
        connection.execute(
            m.users.insert().values(id=USER_ID, identity_subject=SUBJECT)
        )
        connection.execute(
            m.memberships.insert().values(
                org_id=ORG_ID, user_id=USER_ID, role="service"
            )
        )
        # Insert only pre-expansion fields into the prior revision.
        connection.execute(
            m.sessions.insert().values(
                id="legacy",
                org_id=ORG_ID,
                user_id=USER_ID,
                token_hash=digest(TOKEN),
                created_at=datetime.now(UTC),
                expires_at=expires(),
            )
        )
    migrate(url)
    with empty_db.connect() as connection:
        assert current(connection) == "0009_operational_metrics"
        row = connection.execute(select(m.sessions)).mappings().one()
        assert row["id"] == "legacy" and row["csrf_hash"] is None
    store = SessionStore(empty_db)
    assert store.lookup(TOKEN) is None
    store.begin_login("pending", "browser", "nonce", VERIFIER)
    migrate(url, "0003_run_identity", downgrade=True)
    with empty_db.connect() as connection:
        assert "login_attempts" not in inspect(connection).get_table_names()
        assert "csrf_hash" not in [
            c["name"] for c in inspect(connection).get_columns("sessions")
        ]
        assert connection.scalar(select(func.count()).select_from(m.sessions)) == 1
    migrate(url)
    assert store.lookup(TOKEN) is None
