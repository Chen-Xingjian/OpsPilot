"""Local rehearsal is explicit, bounded, loopback-only and credential silent."""

from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography import x509
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event

from app.auth.config import AuthConfig
from app.auth.provider import AuthFailure
from app.auth.store import SessionStore, digest
from app.auth.workbench_lab import LocalProvider, build_lab, certificate
from app.config import Settings
from app.main import create_app


def configuration() -> AuthConfig:
    return AuthConfig(
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Local",
        client_id="localrehearsal",
        domain="https://local-rehearsal.auth.ap-southeast-1.amazoncognito.com",
        origin="https://127.0.0.1:8443",
        database_url="postgresql+psycopg://127.0.0.1/opspilot_n11_unit",
    )


def test_provider_is_local_single_use_and_proof_bound() -> None:
    provider = LocalProvider(configuration(), "synthetic-subject")
    destination = provider.authorization_url("state", "nonce", "verifier")
    assert destination.startswith(configuration().callback_url + "?")
    params = parse_qs(urlsplit(destination).query)
    assert params["state"] == ["state"]
    code = params["code"][0]
    identity = provider.exchange(code, "verifier", digest("nonce"))
    assert identity.subject == "synthetic-subject"
    with pytest.raises(AuthFailure):
        provider.exchange(code, "verifier", digest("nonce"))


@pytest.mark.parametrize("change", ["verifier", "nonce", "expiry", "unknown"])
def test_provider_rejects_unbound_or_expired_codes(
    change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = LocalProvider(configuration(), "synthetic-subject")
    monkeypatch.setattr("app.auth.workbench_lab.time.monotonic", lambda: 100.0)
    destination = provider.authorization_url("state", "nonce", "verifier")
    code = parse_qs(urlsplit(destination).query)["code"][0]
    if change == "expiry":
        monkeypatch.setattr("app.auth.workbench_lab.time.monotonic", lambda: 400.0)
    with pytest.raises(AuthFailure):
        provider.exchange(
            "unknown" if change == "unknown" else code,
            "wrong" if change == "verifier" else "verifier",
            digest("wrong" if change == "nonce" else "nonce"),
        )


def test_provider_bounds_abandoned_attempts() -> None:
    provider = LocalProvider(configuration(), "synthetic-subject")
    for _ in range(64):
        provider.authorization_url("state", "nonce", "verifier")
    with pytest.raises(AuthFailure):
        provider.authorization_url("state", "nonce", "verifier")


def test_certificate_is_private_short_lived_and_only_for_loopback(
    tmp_path: Path,
) -> None:
    cert, key = certificate(tmp_path)
    for path in (cert, key):
        assert path.stat().st_mode & 0o777 == 0o600
    document = x509.load_pem_x509_certificate(cert.read_bytes())
    addresses = document.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    assert [
        str(value) for value in addresses.value.get_values_for_type(x509.IPAddress)
    ] == ["127.0.0.1"]
    assert (
        document.not_valid_after_utc - document.not_valid_before_utc
    ).total_seconds() == 7260
    with pytest.raises(FileExistsError):
        certificate(tmp_path)


@pytest.mark.parametrize(
    "change",
    [
        "production",
        "staging",
        "legacy_demo",
        "remote_origin",
        "remote_db",
        "mismatched_store",
        "missing_provider",
        "unknown_mode",
    ],
)
def test_local_mode_cannot_be_selected_by_unsafe_or_partial_startup(
    change: str,
) -> None:
    config = configuration()
    engine = create_engine(config.database_url)
    try:
        options: dict[str, Any] = {
            "settings": Settings("development", False),
            "auth_config": config,
            "auth_store": SessionStore(engine),
            "auth_provider": LocalProvider(config, "synthetic-subject"),
            "auth_mode": "local_rehearsal",
        }
        if change == "production":
            options["settings"] = Settings("production", False)
        elif change == "staging":
            options["settings"] = Settings("staging", False)
        elif change == "legacy_demo":
            options["settings"] = Settings("development", True)
        elif change == "remote_origin":
            options["auth_config"] = replace(config, origin="https://app.test")
        elif change == "remote_db":
            options["auth_config"] = replace(
                config, database_url="postgresql+psycopg://db.test/test"
            )
        elif change == "mismatched_store":
            options["auth_config"] = replace(
                config, database_url=config.database_url + "_other"
            )
        elif change == "missing_provider":
            options["auth_provider"] = None
        else:
            options["auth_mode"] = "pretend_success"
        with pytest.raises(ValueError):
            create_app(**options)
    finally:
        engine.dispose()


def test_explicit_local_status_is_distinct_from_cognito_without_connecting() -> None:
    config = configuration()
    engine = create_engine(config.database_url)
    try:
        application = create_app(
            Settings("development", False),
            auth_config=config,
            auth_store=SessionStore(engine),
            auth_provider=LocalProvider(config, "synthetic-subject"),
            auth_mode="local_rehearsal",
        )
        with TestClient(application, base_url=config.origin) as client:
            result = client.get("/api/auth/status")
            assert result.json() == {"mode": "local_rehearsal"}
            assert result.headers["cache-control"] == "no-store"
    finally:
        engine.dispose()


@pytest.mark.parametrize("remote", ["origin", "database"])
def test_lab_helper_validates_local_scope_before_database_activity(remote: str) -> None:
    config = configuration()
    origin = "https://app.test" if remote == "origin" else config.origin
    url = (
        "postgresql+psycopg://db.test/test"
        if remote == "database"
        else config.database_url
    )
    engine = create_engine(url)

    def forbidden_connection(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Invalid local rehearsal must not touch the database")

    event.listen(engine, "do_connect", forbidden_connection)
    try:
        with pytest.raises(ValueError, match="loopback-only"):
            build_lab(engine, origin, "service", 1200)
    finally:
        engine.dispose()
