"""Public liveness and scope boundaries for the N03 skeleton."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def test_health_exposes_only_the_documented_liveness_contract(
    client: TestClient,
) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {
        "status": "ok",
        "service": "opspilot-api",
        "version": "0.1.0",
        "scope": "skeleton",
    }


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_health_rejects_mutation_methods(client: TestClient, method: str) -> None:
    response = client.request(method, "/api/health", json={"status": "changed"})

    assert response.status_code == 405
    assert response.headers["allow"] == "GET"


def test_openapi_exposes_no_business_or_mutation_surface(client: TestClient) -> None:
    response = client.get("/openapi.json")

    assert response.status_code == 200
    paths = response.json()["paths"]
    assert set(paths) == {"/api/health"}
    assert set(paths["/api/health"]) == {"get"}


def test_liveness_does_not_reflect_sensitive_inputs_or_require_integrations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sentinel = "synthetic-secret-must-not-leave-the-server"
    monkeypatch.setenv("DATABASE_URL", f"postgresql://invalid/{sentinel}")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", sentinel)

    with TestClient(create_app()) as test_client:
        response = test_client.get(
            "/api/health",
            params={"debug": sentinel},
            headers={"Authorization": f"Bearer {sentinel}"},
        )

    assert response.status_code == 200
    assert response.json()["scope"] == "skeleton"
    assert sentinel not in response.text
    assert sentinel not in str(response.headers)
