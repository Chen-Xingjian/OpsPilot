"""Cloud target, rotation, provider and denial behavior without account access."""

import dataclasses
import json
import os
import signal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import DisconnectionError

from app.answers.generation import NOVA_DESTINATIONS
from app.answers.service import AnswerService
from app.auth.store import SessionStore
from app.cloud import config as configuration
from app.cloud import credentials, runtime
from app.cloud.config import CloudConfig, CloudTarget
from app.cloud.credentials import CredentialsUnavailable, SecretCache
from app.cloud.generation import CloudBedrockGenerator
from app.container.config import SCHEMA, target_url
from app.observability import Telemetry, span


def synthetic_arn(account: str, name: str) -> str:
    """Generate public synthetic identifiers, never credential values."""
    return f"arn:aws:secretsmanager:ap-southeast-1:{account}:secret:{name}"


@pytest.fixture
def config() -> CloudConfig:
    return CloudConfig(
        account_id="123456789012",
        deployment_id="opspilot-demo-test",
        host="opspilot-demo-test.abcdefghijkl.ap-southeast-1.rds.amazonaws.com",
        database="opspilot",
        role="api",
        secret_arn=synthetic_arn(
            "123456789012", "/opspilot-demo-test/application/api-aBcDeF"
        ),
        origin="https://app.example.com",
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_example",
        client_id="examplepublicclient",
        domain="https://example.auth.ap-southeast-1.amazoncognito.com",
    )


def payload(config: CloudConfig, **changes: Any) -> dict[str, Any]:
    value = {
        "host": config.host,
        "port": 5432,
        "dbname": config.database,
        "username": config.username,
        "password": "a" * 32,
    }
    if config.role == "api":
        value.update(reader_username="opspilot_reader", reader_password="b" * 32)
    value.update(changes)
    return {
        "ARN": config.secret_arn,
        "VersionId": "0" * 32,
        "VersionStages": ["AWSCURRENT"],
        "SecretString": json.dumps(value),
    }


def worker_config(config: CloudConfig) -> CloudConfig:
    return dataclasses.replace(
        config,
        role="worker",
        secret_arn=config.secret_arn.replace(
            "/api-",
            "/worker-",
        ),
    )


@pytest.mark.parametrize(
    "change",
    [
        {"account_id": "x"},
        {"deployment_id": "another"},
        {"host": "127.0.0.1"},
        {"host": "opspilot-db"},
        {"host": "db.x.us-east-1.rds.amazonaws.com"},
        {"host": "db.x.ap-southeast-1.rds.amazonaws.com.evil.example"},
        {"database": "postgres"},
        {"database": "opspilot?sslmode=disable"},
        {"secret_arn": synthetic_arn("999999999999", "wrong")},
        {"origin": "https://127.0.0.1"},
        {"origin": "http://app.example.com"},
        {"origin": "https://app.example.com:443"},
        {"origin": "https://app.local"},
        {"origin": "https://app.example.com/path"},
        {"role": "admin"},
    ],
)
def test_reject_untrusted_cloud_targets(
    config: CloudConfig, change: dict[str, Any]
) -> None:
    with pytest.raises(ValueError):
        dataclasses.replace(config, **change)


def environment(config: CloudConfig) -> dict[str, str]:
    return {
        "OPSPILOT_CLOUD_PROFILE": "n22-cloud",
        "OPSPILOT_ENV": "production",
        "OPSPILOT_CLOUD_ACCOUNT_ID": config.account_id,
        "OPSPILOT_CLOUD_DEPLOYMENT_ID": config.deployment_id,
        "OPSPILOT_CLOUD_RDS_HOST": config.host,
        "OPSPILOT_CLOUD_DATABASE": config.database,
        "OPSPILOT_CLOUD_SECRET_ARN": config.secret_arn,
        "OPSPILOT_CLOUD_ROLE": config.role,
        "OPSPILOT_AUTH_ORIGIN": config.origin,
        "OPSPILOT_COGNITO_ISSUER": config.issuer,
        "OPSPILOT_COGNITO_CLIENT_ID": config.client_id,
        "OPSPILOT_COGNITO_DOMAIN": config.domain,
        "AWS_CONTAINER_CREDENTIALS_FULL_URI": configuration.POD_URI,
        "AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE": configuration.POD_TOKEN,
    }


@pytest.mark.parametrize(
    "key,value",
    [
        ("OPSPILOT_CLOUD_PROFILE", "n20-local"),
        ("OPSPILOT_DEV_IDENTITY", "true"),
        ("OPSPILOT_ENV", "development"),
        ("OPSPILOT_DATABASE_URL", "hidden-password"),
        ("AWS_ACCESS_KEY_ID", "static-key"),
        ("AWS_PROFILE", "default"),
        ("AWS_CONTAINER_CREDENTIALS_FULL_URI", "https://evil.example"),
        ("AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE", "/tmp/token"),
        ("AWS_ENDPOINT_URL", "https://evil.example"),
    ],
)
def test_environment_refuses_local_credentials_and_redirects(
    config: CloudConfig,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    value: str,
) -> None:
    monkeypatch.setattr(os, "environ", environment(config))
    assert CloudConfig.from_environment() == config
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError) as error:
        CloudConfig.from_environment()
    assert "hidden-password" not in str(error.value)


@pytest.mark.parametrize(
    "change",
    [
        {"host": "wrong.example"},
        {"port": "5432"},
        {"dbname": "postgres"},
        {"username": "postgres"},
        {"reader_username": "opspilot_api"},
        {"password": "x" * 5},
        {"password": "x" * 129},
        {"password": "a" * 31 + "\n"},
        {"reader_password": "a" * 32},
        {"sslmode": "disable"},
    ],
)
def test_secret_cannot_override_target_or_security(
    config: CloudConfig,
    change: dict[str, Any],
) -> None:
    with pytest.raises(CredentialsUnavailable) as error:
        credentials.parse_secret(config, payload(config, **change))
    assert "a" * 32 not in str(error.value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("ARN", "wrong"),
        ("VersionId", "short"),
        ("VersionStages", ["AWSPREVIOUS"]),
        (
            "SecretString",
            "{"
            + ",".join(f'"password":{json.dumps(c * 32)}' for c in ("a", "b"))
            + "}",
        ),
        ("SecretString", "x" * 8193),
    ],
)
def test_secret_response_is_bound_to_exact_current_version(
    config: CloudConfig,
    field: str,
    value: object,
) -> None:
    response = payload(config)
    response[field] = value
    with pytest.raises(CredentialsUnavailable):
        credentials.parse_secret(config, response)


def test_worker_cannot_fetch_reader_credentials(config: CloudConfig) -> None:
    worker = worker_config(config)
    value = credentials.parse_secret(worker, payload(worker))
    assert value.reader_password is None
    with pytest.raises(ValueError):
        worker.url(reader=True)
    with pytest.raises(CredentialsUnavailable):
        credentials.parse_secret(worker, payload(worker, reader_password="b" * 32))


def test_rotation_invalidates_expired_cache_without_stale_fallback(
    config: CloudConfig,
) -> None:
    client = MagicMock()
    client.get_secret_value.return_value = payload(config)
    now = [0.0]
    cache = SecretCache(config, client, clock=lambda: now[0])
    first = cache.current()
    now[0] = 59
    assert cache.current() is first
    client.get_secret_value.assert_called_once_with(
        SecretId=config.secret_arn, VersionStage="AWSCURRENT"
    )
    assert "a" * 32 not in repr(first)
    now[0] = 60
    client.get_secret_value.side_effect = RuntimeError("sensitive")
    with pytest.raises(CredentialsUnavailable, match="unavailable"):
        cache.current()
    now[0] = 61
    with pytest.raises(CredentialsUnavailable):
        cache.current()
    assert client.get_secret_value.call_count == 2
    now[0] = 65
    client.get_secret_value.side_effect = None
    client.get_secret_value.return_value = {
        **payload(config, password="c" * 32),
        "VersionId": "1" * 32,
    }
    assert cache.current().password == "c" * 32


def test_new_connections_use_verified_tls_and_latest_secret(
    config: CloudConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    client.get_secret_value.return_value = payload(config)
    cache = SecretCache(config, client)
    engine = credentials.engine_for(config, cache)
    try:
        args, params = engine.dialect.create_connect_args(engine.url)
        record = SimpleNamespace(info={})
        for listener in engine.dialect.dispatch.do_connect:
            listener(engine.dialect, record, args, params)
        assert params["password"] == "a" * 32
        assert engine.url.password is None and record.info["secret_version"] == "0" * 32
        # Observe the real SQLAlchemy connection boundary without network I/O.
        observed: dict[str, Any] = {}

        class ConnectionObserved(Exception):
            pass

        def capture(*args: Any, **kwargs: Any) -> None:
            observed.update(kwargs)
            raise ConnectionObserved()

        monkeypatch.setattr(engine.dialect, "connect", capture)
        with pytest.raises(ConnectionObserved):
            engine.connect()
        assert observed["sslmode"] == "verify-full"
        assert observed["sslrootcert"] == str(configuration.RDS_CA)
        assert observed["host"] == config.host
        assert observed["password"] == "a" * 32
        record.info["secret_version"] = "1" * 32
        with pytest.raises(DisconnectionError):
            engine.pool.dispatch.checkout(MagicMock(), record, MagicMock())
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "identity",
    [
        ("wrong", "opspilot_api", True),
        ("opspilot", "postgres", True),
        ("opspilot", "opspilot_api", False),
    ],
)
def test_cloud_readiness_rejects_wrong_database_role_or_tls(
    config: CloudConfig,
    identity: tuple[str, str, bool],
) -> None:
    connection = MagicMock()
    connection.execute.return_value.one.return_value = identity
    with pytest.raises(ValueError):
        CloudTarget(config).verify(connection)


@pytest.mark.parametrize("schema,permissions", [("old", True), (SCHEMA, False)])
def test_cloud_readiness_rejects_schema_and_excess_permissions(
    config: CloudConfig,
    schema: str,
    permissions: bool,
) -> None:
    connection = MagicMock()
    connection.execute.return_value.one.return_value = (
        config.database,
        config.username,
        True,
    )
    connection.scalar.side_effect = [schema, permissions]
    with pytest.raises(ValueError):
        CloudTarget(config).verify(connection)


def test_local_target_guard_is_unchanged(config: CloudConfig) -> None:
    with pytest.raises(ValueError, match="local-container"):
        target_url(config.url().render_as_string(), "opspilot_app")


def test_cloud_login_redirect_uses_real_provider_without_secret_or_fake_identity(
    config: CloudConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    client.get_secret_value.return_value = payload(config)
    cache = SecretCache(config, client)
    monkeypatch.setattr(SessionStore, "begin_login", lambda *args: None)
    with TestClient(runtime.api(config, cache), base_url=config.origin) as browser:
        result = browser.get("/api/auth/login", follow_redirects=False)
        assert result.status_code == 303
        assert result.headers["location"].startswith(
            config.domain + "/oauth2/authorize?"
        )
        assert "code_challenge=" in result.headers["location"]
        assert "client_secret" not in result.headers["location"]
        result = browser.get("/api/orders/syn-order-000001")
        assert result.status_code == 401
        assert "1168" not in result.text
    client.get_secret_value.assert_not_called()


def test_readiness_and_liveness_distinguish_dependency_outage(
    config: CloudConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    cache = SecretCache(config, client)
    failure = MagicMock(side_effect=CredentialsUnavailable())
    monkeypatch.setattr(runtime, "dependencies", failure)
    with TestClient(runtime.api(config, cache), base_url=config.origin) as browser:
        assert browser.get("/api/health").status_code == 200
        assert browser.get("/api/ready").status_code == 503
        failure.side_effect = None
        assert browser.get("/api/ready").json() == {"status": "ready"}


def test_cloud_api_and_worker_identities_are_not_interchangeable(
    config: CloudConfig,
) -> None:
    with pytest.raises(ValueError):
        runtime.api(worker_config(config))
    with pytest.raises(ValueError):
        runtime.probe_worker(config)


def test_worker_liveness_never_loads_credentials(
    config: CloudConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime, "check_heartbeat", lambda **kw: None)
    client = MagicMock(side_effect=AssertionError("No provider in liveness"))
    monkeypatch.setattr(runtime, "secret_client", client)
    runtime.probe_worker(worker_config(config), liveness=True)
    client.assert_not_called()


@pytest.mark.parametrize("fault", ["identity", "role", "schema", "privileges"])
def test_every_checkout_rejects_wrong_target_or_privilege_before_business_sql(
    config: CloudConfig,
    fault: str,
) -> None:
    dbapi = MagicMock()
    cursor = dbapi.cursor.return_value.__enter__.return_value
    responses: list[object] = [
        (config.database, config.username, True),
        (True,),
        (SCHEMA,),
        (True,),
    ]
    slot = {"identity": 0, "role": 1, "schema": 2, "privileges": 3}[fault]
    responses[slot] = (False,)
    cursor.fetchone.side_effect = responses
    with pytest.raises(ValueError):
        CloudTarget(config).verify_checkout(dbapi, reader=False)
    dbapi.rollback.assert_called_once()
    assert cursor.execute.call_count == slot + 1


def test_validated_checkout_rolls_back_only_metadata_transaction(
    config: CloudConfig,
) -> None:
    dbapi = MagicMock()
    cursor = dbapi.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [
        (config.database, config.username, True),
        (True,),
        (SCHEMA,),
        (True,),
    ]
    CloudTarget(config).verify_checkout(dbapi, reader=False)
    dbapi.rollback.assert_called_once()
    assert all(
        call.args[0].startswith("SELECT") for call in cursor.execute.call_args_list
    )


@pytest.mark.parametrize(
    "change",
    [
        {"source_commit": "main"},
        {"source_commit": ""},
        {"source_commit": "a" * 39},
        {"telemetry_enabled": "true"},
        {"telemetry_enabled": True},
    ],
)
def test_cloud_diagnostics_refuse_unbound_or_ambiguous_config(
    config: CloudConfig, change: dict[str, Any]
) -> None:
    with pytest.raises(ValueError):
        dataclasses.replace(config, **change)


def test_cloud_diagnostics_environment_requires_exact_activation_and_source(
    config: CloudConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    values = environment(config)
    values["OPSPILOT_CLOUD_TELEMETRY_ENABLED"] = "true"
    monkeypatch.setattr(os, "environ", values)
    with pytest.raises(ValueError):
        CloudConfig.from_environment()
    values["OPSPILOT_CLOUD_SOURCE_COMMIT"] = "a" * 40
    selected = CloudConfig.from_environment()
    assert selected.telemetry_enabled is True
    assert selected.release_id == "git:" + "a" * 40
    values["OPSPILOT_CLOUD_TELEMETRY_ENABLED"] = "TRUE"
    with pytest.raises(ValueError):
        CloudConfig.from_environment()


def test_cloud_default_has_no_model_discovery_or_telemetry(
    config: CloudConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "environ", {})
    construct = MagicMock(side_effect=AssertionError("No model discovery"))
    monkeypatch.setattr(runtime, "CloudBedrockGenerator", construct)
    secrets = MagicMock()
    application = runtime.api(config, SecretCache(config, secrets))
    with TestClient(application) as browser:
        response = browser.get("/api/health")
        assert response.status_code == 200
        assert "x-opspilot-trace-id" not in response.headers
        assert application.state.cloud_model_enabled is False
        assert application.state.cloud_telemetry is None
    construct.assert_not_called()
    secrets.get_secret_value.assert_not_called()


def test_cloud_http_uses_real_local_sdk_without_exposing_lab_or_private_data(
    config: CloudConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "environ", {})
    selected = dataclasses.replace(
        config, source_commit="a" * 40, telemetry_enabled=True
    )
    secrets = MagicMock()
    application = runtime.api(selected, SecretCache(selected, secrets))
    telemetry: Telemetry = application.state.cloud_telemetry
    with TestClient(application, base_url=selected.origin) as browser:
        response = browser.get("/api/health?private=synthetic-private-marker")
        assert response.status_code == 200
        assert response.headers["x-opspilot-release-id"] == selected.release_id
        assert len(response.headers["x-opspilot-telemetry-receipt"]) == 64
        for path in (
            "/__lab/snapshot",
            "/__lab/observability",
            "/api/__lab/backend-timeout",
            "/api/__lab/model-recover",
        ):
            assert browser.get(path).status_code == 404
        records = telemetry.snapshot()
        assert records[0]["trace_id"] == response.headers["x-opspilot-trace-id"]
        assert all(r["attributes"]["rehearsal"] is False for r in records)
        assert "synthetic-private-marker" not in json.dumps(records)
    count = len(telemetry.snapshot())
    with telemetry.span("http", "http.request"):
        pass
    assert len(telemetry.snapshot()) == count
    secrets.get_secret_value.assert_not_called()


def test_cloud_partial_startup_disposes_created_engine_and_telemetry(
    config: CloudConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "environ", {})
    selected = dataclasses.replace(
        config, source_commit="a" * 40, telemetry_enabled=True
    )
    recorder = MagicMock()
    monkeypatch.setattr(runtime, "Telemetry", lambda *a, **kw: recorder)
    engine = MagicMock()
    monkeypatch.setattr(
        runtime, "engine_for", MagicMock(side_effect=[engine, ValueError("reader")])
    )
    with pytest.raises(ValueError, match="reader"):
        runtime.api(selected, SecretCache(selected, MagicMock()))
    engine.dispose.assert_called_once()
    recorder.close.assert_called_once()


def test_cloud_worker_records_real_sdk_run_and_closes_owned_recorder(
    config: CloudConfig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(os, "environ", {})
    selected = dataclasses.replace(
        worker_config(config), source_commit="a" * 40, telemetry_enabled=True
    )
    callbacks: dict[int, Any] = {}
    monkeypatch.setattr(
        signal,
        "signal",
        lambda number, callback: callbacks.update({number: callback}),
    )
    monkeypatch.setattr(runtime, "HEARTBEAT", tmp_path / "worker-health")
    monkeypatch.setattr(runtime, "secret_client", MagicMock())
    engine = MagicMock()
    monkeypatch.setattr(runtime, "engine_for", lambda *a, **kw: engine)
    monkeypatch.setattr(runtime, "dependencies", lambda *a: None)
    monkeypatch.setattr(runtime, "heartbeat", lambda **kw: None)
    recorders: list[Telemetry] = []

    def recorder(*args: Any, **kwargs: Any) -> Telemetry:
        result = Telemetry(*args, **kwargs)
        recorders.append(result)
        return result

    class Store:
        def claim(self, worker_id: str) -> object:
            return object()

        def run_claim(self, claim: object, **kwargs: Any) -> None:
            with span("agent", "agent.run", run_id="run-" + "b" * 32):
                callbacks[signal.SIGTERM](None, None)

    monkeypatch.setattr(runtime, "Telemetry", recorder)
    monkeypatch.setattr(runtime, "RunStore", lambda _: Store())
    runtime.run_worker(selected)
    records = recorders[0].snapshot()
    assert len(records) == 1
    assert records[0]["run_id"] == "run-" + "b" * 32
    assert records[0]["release_id"] == selected.release_id
    assert records[0]["attributes"]["rehearsal"] is False
    with recorders[0].span("agent", "agent.run"):
        pass
    assert recorders[0].snapshot() == records
    engine.dispose.assert_called_once()


def enabled_model_environment() -> dict[str, str]:
    return {
        "OPSPILOT_CLOUD_MODEL_ENABLED": "true",
        "OPSPILOT_CLOUD_MODEL_ID": "apac.amazon.nova-lite-v1:0",
        "OPSPILOT_CLOUD_MODEL_REGIONS": ",".join(NOVA_DESTINATIONS),
        "OPSPILOT_CLOUD_MODEL_AUTHORIZATION_REFERENCE": "synthetic-unit-only",
        "OPSPILOT_CLOUD_MODEL_BUDGET_USD": "0.10",
        "OPSPILOT_CLOUD_MODEL_ESTIMATED_CALL_USD": "0.01",
        "OPSPILOT_CLOUD_MODEL_MAX_CALLS": "2",
    }


def test_cloud_selected_model_is_wired_to_existing_answer_service_without_calls(
    config: CloudConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main

    monkeypatch.setattr(os, "environ", enabled_model_environment())
    selected = dataclasses.replace(config, source_commit="a" * 40)
    construct = MagicMock(wraps=AnswerService)
    monkeypatch.setattr(main, "AnswerService", construct)
    secret = MagicMock()
    application = runtime.api(selected, SecretCache(selected, secret))
    generator = construct.call_args.args[1]
    assert isinstance(generator, CloudBedrockGenerator)
    assert generator.config.enabled is True
    assert generator.model_id == "apac.amazon.nova-lite-v1:0"
    assert generator.reserved_usd == 0
    with TestClient(application, base_url=selected.origin) as browser:
        assert browser.get("/api/health").status_code == 200
        assert application.state.cloud_model_enabled is True
    secret.get_secret_value.assert_not_called()


def test_cloud_model_missing_source_or_worker_activation_fails_before_credentials(
    config: CloudConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "environ", enabled_model_environment())
    discover = MagicMock(side_effect=AssertionError("No credential discovery"))
    monkeypatch.setattr(runtime, "secret_client", discover)
    with pytest.raises(ValueError, match="source commit"):
        runtime.api(config)
    selected = dataclasses.replace(worker_config(config), source_commit="a" * 40)
    with pytest.raises(ValueError, match="cannot enable model"):
        runtime.run_worker(selected)
    with pytest.raises(ValueError, match="cannot enable model"):
        runtime.probe_worker(selected, liveness=True)
    discover.assert_not_called()
