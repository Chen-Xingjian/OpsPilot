"""Configuration cannot turn local simulation into production identity."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.orders.fixtures import FixtureSnapshot


def test_default_disables_business_and_never_loads_fixtures_or_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_load(_: Path) -> FixtureSnapshot:
        raise AssertionError("Disabled mode attempted fixture access")

    def unexpected_model() -> None:
        raise AssertionError("Disabled mode attempted fake-model construction")

    monkeypatch.setattr("app.main.load_snapshot", unexpected_load)
    monkeypatch.setattr("app.main.FakeModel", unexpected_model)
    with TestClient(create_app()) as client:
        assert client.get("/api/health").status_code == 200
        assert set(client.get("/openapi.json").json()["paths"]) == {"/api/health"}
        assert client.get("/api/orders/syn-order-000035").status_code == 404


@pytest.mark.parametrize(
    "environment", ["production", "staging", "unknown", "DEVELOPMENT", ""]
)
def test_invalid_environment_fails_before_data_access(
    environment: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPSPILOT_ENV", environment)
    monkeypatch.setenv("OPSPILOT_DEV_IDENTITY", "true")

    def unexpected_load(_: Path) -> FixtureSnapshot:
        raise AssertionError("Forbidden configuration reached fixture loading")

    monkeypatch.setattr("app.main.load_snapshot", unexpected_load)
    with pytest.raises(ValueError):
        create_app()


@pytest.mark.parametrize("value", ["1", "0", "yes", "TRUE", "False", "", " true "])
def test_identity_flag_has_no_truthy_coercion(
    value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPSPILOT_ENV", "development")
    monkeypatch.setenv("OPSPILOT_DEV_IDENTITY", value)
    with pytest.raises(ValueError):
        Settings.from_environment()


@pytest.mark.parametrize("environment", ["development", "staging", "production"])
def test_explicit_disabled_setting_registers_only_health(
    environment: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPSPILOT_ENV", environment)
    monkeypatch.setenv("OPSPILOT_DEV_IDENTITY", "false")
    with TestClient(create_app()) as client:
        assert set(client.get("/openapi.json").json()["paths"]) == {"/api/health"}
