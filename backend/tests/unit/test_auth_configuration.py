"""Authentication stays explicit, HTTPS-only and free of credential logs."""

import logging
import secrets
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.auth.config import AuthConfig
from app.auth.routes import RedactAccessQuery
from app.config import Settings
from app.main import create_app


def config() -> AuthConfig:
    return AuthConfig(
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Test",
        client_id="testclient",
        domain="https://test.auth.ap-southeast-1.amazoncognito.com",
        origin="https://app.test",
        database_url="postgresql+psycopg://127.0.0.1/opspilot_n07_test",
        client_secret=secrets.token_urlsafe(32),
    )


def test_disabled_surface_does_not_connect_or_fake_login() -> None:
    with TestClient(create_app()) as client:
        assert client.get("/api/auth/status").json() == {"mode": "unconfigured"}
        for path in ("/api/auth/login", "/api/auth/callback", "/api/me"):
            response = client.get(path)
            assert response.status_code == 503
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["referrer-policy"] == "no-referrer"
        assert client.post("/api/auth/logout").status_code == 503


def test_identity_modes_cannot_be_mixed() -> None:
    with pytest.raises(ValueError, match="cannot run together"):
        create_app(Settings("development", True), auth_config=config())


@pytest.mark.parametrize(
    "origin",
    [
        "http://app.test",
        "https://app.test/",
        "https://app.test?redirect=evil",
        "https://app.test#fragment",
        "https://user@evil.test",
        "https://app.test:99999",
        "https://app.test\\evil",
        "https://app.test\n",
        "https://app.test:0",
    ],
)
def test_origin_must_be_exact_https(origin: str) -> None:
    with pytest.raises(ValueError):
        replace(config(), origin=origin)


@pytest.mark.parametrize(
    "database_url",
    [
        "sqlite://",
        "postgresql+psycopg://127.0.0.1/",
        "postgresql+psycopg:///db",
        "postgresql+psycopg://127.0.0.1/db?host=elsewhere",
    ],
)
def test_shared_database_target_is_explicit(database_url: str) -> None:
    with pytest.raises(ValueError):
        replace(config(), database_url=database_url)


def test_configuration_failure_and_repr_do_not_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configuration = config()
    assert configuration.client_secret is not None
    assert configuration.client_secret not in repr(configuration)
    assert configuration.database_url not in repr(configuration)
    monkeypatch.setenv("OPSPILOT_AUTH_ENABLED", "true")
    monkeypatch.delenv("OPSPILOT_COGNITO_ISSUER", raising=False)
    with pytest.raises(ValueError, match="incomplete or invalid"):
        AuthConfig.from_environment()
    monkeypatch.setenv("OPSPILOT_AUTH_ENABLED", "yes")
    with pytest.raises(ValueError, match="true or false"):
        AuthConfig.from_environment()


def test_access_log_omits_callback_query() -> None:
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        (
            "127.0.0.1",
            "GET",
            "/api/auth/callback?code=private&state=secret",
            "1.1",
            303,
        ),
        None,
    )
    assert RedactAccessQuery().filter(record)
    assert "/api/auth/callback" in record.getMessage()
    assert "private" not in record.getMessage() and "secret" not in record.getMessage()


def test_auth_rejects_body_without_reflecting_it() -> None:
    with TestClient(create_app()) as client:
        result = client.post("/api/auth/logout", content=b"private-provider-token")
        assert result.status_code == 400
        assert "private-provider-token" not in result.text
