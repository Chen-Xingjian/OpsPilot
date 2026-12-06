"""Fail-closed N20 targeting, dependency health and worker progress contracts."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL

from app.analytics.service import AnalyticsService
from app.auth.config import AuthConfig
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService
from app.container import bootstrap as seed
from app.container import config, runtime
from app.db.migrate import local_url


def url(role: str, password: str = "a" * 36) -> URL:
    return URL.create(
        "postgresql+psycopg",
        username=role,
        password=password,
        host="opspilot-db",
        port=5432,
        database="opspilot_n20_" + "b" * 32,
    )


@pytest.fixture
def target() -> config.ContainerTarget:
    return config.ContainerTarget(
        url("opspilot_app"),
        url("opspilot_reader", "c" * 36),
        "opspilot-n20:" + "d" * 64,
    )


@pytest.mark.parametrize(
    "change",
    [
        {"host": "127.0.0.1"},
        {"host": "remote.example"},
        {"port": 15432},
        {"drivername": "postgresql"},
        {"database": "production"},
        {"database": "opspilot_n20_" + "B" * 32},
        {"username": "postgres"},
        {"password": "x" * 5},
        {"query": {"hostaddr": "127.0.0.1"}},
    ],
)
def test_container_dsn_rejects_alternate_targets_without_secret_echo(
    change: dict[str, Any],
) -> None:
    value = url("opspilot_app").set(**change).render_as_string(hide_password=False)
    with pytest.raises(ValueError, match="Invalid isolated") as error:
        config.target_url(value, "opspilot_app")
    assert value not in str(error.value)
    assert "a" * 36 not in str(error.value)


def test_existing_local_guard_still_rejects_container_service_target() -> None:
    with pytest.raises(ValueError, match="loopback"):
        local_url(url("opspilot_app").render_as_string(hide_password=False))


def test_profile_requires_exact_mount_and_explicit_opt_in(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    marker = tmp_path / "owner-token"
    marker.write_text("e" * 64)
    monkeypatch.setattr(config, "OWNER_FILE", marker)
    monkeypatch.setenv(
        "OPSPILOT_DATABASE_URL",
        url("opspilot_app").render_as_string(hide_password=False),
    )
    monkeypatch.setenv(
        "OPSPILOT_ANALYTICS_DATABASE_URL",
        url("opspilot_reader", "c" * 36).render_as_string(hide_password=False),
    )
    monkeypatch.delenv("OPSPILOT_CONTAINER_PROFILE", raising=False)
    with pytest.raises(ValueError, match="Explicit"):
        config.ContainerTarget.from_environment()
    monkeypatch.setenv("OPSPILOT_CONTAINER_PROFILE", "n20-local")
    monkeypatch.setenv("OPSPILOT_N20_DATABASE_HOST", "opspilot-db")
    created = config.ContainerTarget.from_environment()
    assert created.marker == "opspilot-n20:" + hashlib.sha256(b"e" * 64).hexdigest()
    monkeypatch.setenv("OPSPILOT_N20_OWNER_TOKEN_FILE", "/tmp/other")
    with pytest.raises(ValueError, match="Explicit"):
        config.ContainerTarget.from_environment()


@pytest.mark.parametrize("payload", [b"a" * 63, b"a" * 64 + b"\n", b"a" * 10000])
def test_mounted_secret_has_exact_bounded_bytes(tmp_path: Path, payload: bytes) -> None:
    path = tmp_path / "token"
    path.write_bytes(payload)
    with pytest.raises(ValueError, match="Invalid mounted"):
        config.secret_file(path, r"[a-f0-9]{64}")


def connection(target: config.ContainerTarget, *scalars: object) -> MagicMock:
    result = MagicMock()
    result.execute.return_value.one.return_value = (
        target.app_url.database,
        target.marker,
    )
    result.scalar.side_effect = scalars
    return result


def engine(connection: MagicMock) -> MagicMock:
    result = MagicMock(spec=Engine)
    result.begin.return_value.__enter__.return_value = connection
    return result


@pytest.mark.parametrize(
    "fault", ["marker", "schema", "privileged_role", "fixtures", "index", "reader"]
)
def test_readiness_rejects_real_dependency_invariants(
    target: config.ContainerTarget, fault: str
) -> None:
    values: list[object] = [config.SCHEMA, True, 1, 84]
    if fault in {"schema", "privileged_role", "fixtures", "index"}:
        index = {"schema": 0, "privileged_role": 1, "fixtures": 2, "index": 3}[fault]
        values[index] = "old" if fault == "schema" else (False if index == 1 else 0)
    app = connection(target, *values)
    if fault == "marker":
        app.execute.return_value.one.return_value = (
            target.app_url.database,
            "wrong-owner",
        )
    reader = connection(target, fault != "reader")
    with pytest.raises(ValueError):
        runtime.dependencies(target, engine(app), engine(reader))


def test_ready_requires_live_reader_privileges_without_alembic_read(
    target: config.ContainerTarget,
) -> None:
    app = connection(target, config.SCHEMA, True, 1, 84)
    reader = connection(target, True)
    runtime.dependencies(target, engine(app), engine(reader))
    statements = [str(call.args[0]) for call in reader.scalar.call_args_list]
    assert len(statements) == 1 and "has_function_privilege" in statements[0]
    assert "alembic_version" not in statements[0]


def test_analytics_service_dns_requires_matching_validated_target(
    target: config.ContainerTarget,
) -> None:
    app = create_engine(target.app_url)
    reader = create_engine(target.reader_url)
    try:
        authorization = AuthorizationService(SessionStore(app))
        allowed = AnalyticsService(authorization, reader, container_target=target)
        assert allowed.container_target == target
        with pytest.raises(ValueError, match="validated runtime target"):
            AnalyticsService(authorization, app, container_target=target)
        with pytest.raises(Exception) as denied:
            AnalyticsService(authorization, reader)._read("unused", MagicMock())
        assert type(denied.value).__name__ == "AnalyticsUnavailable"
    finally:
        app.dispose()
        reader.dispose()


def test_api_dependency_failure_is_503_without_sensitive_detail(
    target: config.ContainerTarget,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth = AuthConfig(
        "https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_synthetic",
        "n20synthetic",
        "https://n20-synthetic.auth.ap-southeast-1.amazoncognito.com",
        "https://127.0.0.1:8443",
        target.app_url.render_as_string(hide_password=False),
    )
    monkeypatch.setattr(AuthConfig, "from_environment", lambda: auth)
    dependency = MagicMock(side_effect=ValueError("secret-sentinel-not-for-http"))
    monkeypatch.setattr(runtime, "dependencies", dependency)
    with TestClient(runtime.api(target), base_url="https://127.0.0.1:8443") as client:
        response = client.get("/api/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "not_ready"}
        assert "secret-sentinel" not in response.text
        assert client.get("/api/health").status_code == 200
        dependency.side_effect = None
        assert client.get("/api/ready").json() == {"status": "ready"}
        assert client.get("/api/me").status_code == 401
        login = client.get("/api/auth/login", follow_redirects=False)
        assert login.status_code == 503
        assert login.json()["code"] == "authentication_unavailable"
        assert "location" not in login.headers
        assert "set-cookie" not in login.headers
        monkeypatch.setattr(
            SessionStore,
            "consume_login",
            lambda *_: SimpleNamespace(verifier="v" * 48, nonce_hash="n" * 64),
        )
        create_session = MagicMock(
            side_effect=AssertionError("No identity grant allowed")
        )
        monkeypatch.setattr(SessionStore, "create_session", create_session)
        callback = client.get(
            "/api/auth/callback",
            params={"state": "s" * 43, "code": "local-code"},
            headers={"cookie": "__Host-opspilot-login=" + "b" * 43},
            follow_redirects=False,
        )
        assert callback.status_code == 400
        assert "location" not in callback.headers
        assert "__Host-opspilot-session" not in callback.headers.get("set-cookie", "")
        create_session.assert_not_called()


@pytest.fixture
def heartbeat_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "heartbeat"
    monkeypatch.setattr(runtime, "HEARTBEAT", path)
    monkeypatch.setattr(runtime, "process_start", lambda _: "1234")
    monkeypatch.setattr("app.container.runtime.time.monotonic", lambda: 100.0)
    monkeypatch.setattr("app.container.runtime.os.kill", lambda *_: None)
    runtime.heartbeat(ready=True)
    return path


@pytest.mark.parametrize(
    "changes",
    [
        {"monotonic": 79.0},
        {"monotonic": 101.0},
        {"monotonic": float("nan")},
        {"pid": True},
        {"start": "different-process"},
        {"ready": False},
    ],
)
def test_worker_probe_rejects_stale_wrong_process_or_unready(
    heartbeat_file: Path,
    changes: dict[str, Any],
) -> None:
    value = json.loads(heartbeat_file.read_text())
    value.update(changes)
    heartbeat_file.write_text(json.dumps(value))
    with pytest.raises(ValueError):
        runtime.check_heartbeat()


def test_worker_liveness_survives_outage_but_readiness_does_not(
    heartbeat_file: Path,
    target: config.ContainerTarget,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime.heartbeat(ready=False)
    factory = MagicMock(
        side_effect=AssertionError("liveness must not query the database")
    )
    monkeypatch.setattr(runtime, "engine_for", factory)
    runtime.probe_worker(target, liveness=True)
    with pytest.raises(ValueError):
        runtime.probe_worker(target)
    factory.assert_not_called()


@pytest.mark.parametrize(
    "fault", ["wrong_owner", "nonempty", "roles_exist", "bad_token", "bad_csrf"]
)
def test_bootstrap_rejects_unowned_or_reused_database_before_migration(
    target: config.ContainerTarget,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fault: str,
) -> None:
    monkeypatch.setattr(seed, "BOOTSTRAP_DIRECTORY", tmp_path)
    for role, char in (("service", "a"), ("analyst", "b")):
        (tmp_path / (role + "-token")).write_text(
            char * (64 if fault == "bad_token" else 43)
        )
        (tmp_path / (role + "-csrf")).write_text(
            char * 64 if fault == "bad_csrf" else digest("csrf:" + char * 43)
        )
    monkeypatch.setenv(
        "OPSPILOT_BOOTSTRAP_DATABASE_URL",
        url("postgres", "e" * 36).render_as_string(hide_password=False),
    )
    conn = connection(target, fault == "nonempty", fault == "roles_exist")
    if fault == "wrong_owner":
        conn.execute.return_value.one.return_value = (target.app_url.database, "wrong")
    factory = MagicMock(return_value=engine(conn))
    monkeypatch.setattr(seed, "engine_for", factory)
    migrate = MagicMock()
    monkeypatch.setattr("app.container.bootstrap.command.upgrade", migrate)
    with pytest.raises(ValueError):
        seed.bootstrap(target)
    migrate.assert_not_called()
    if fault in {"bad_token", "bad_csrf"}:
        factory.assert_not_called()


def test_local_profile_never_exchanges_synthetic_identity_credentials() -> None:
    from app.auth.provider import AuthFailure

    provider = runtime.UnavailableLocalProvider()
    with pytest.raises(AuthFailure):
        provider.authorization_url("state", "nonce", "verifier")
    with pytest.raises(AuthFailure):
        provider.exchange("code", "verifier", "nonce")
