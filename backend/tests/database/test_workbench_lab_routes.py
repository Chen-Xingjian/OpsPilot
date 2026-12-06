"""Synthetic provider uses the unchanged live PostgreSQL cookie session boundary."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.auth.routes import SESSION_COOKIE
from app.auth.workbench_lab import build_lab
from app.db.migrate import ROOT
from app.retrieval.ingest import ingest

ORIGIN = "https://127.0.0.1:8443"


@pytest.fixture
def frontend_assets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<main>Synthetic workbench test</main>")
    monkeypatch.setattr("app.auth.pages.FRONTEND", tmp_path)


def login(client: TestClient) -> None:
    redirect = client.get("/api/auth/login", follow_redirects=False)
    assert redirect.status_code == 303
    assert redirect.headers["location"].startswith(ORIGIN + "/api/auth/callback?")
    callback = client.get(redirect.headers["location"], follow_redirects=False)
    assert callback.status_code == 303
    assert callback.headers["location"] == "/auth"
    cookie = callback.headers["set-cookie"]
    assert SESSION_COOKIE in cookie
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "Domain=" not in cookie


def test_local_login_current_identity_evidence_and_logout_use_real_sessions(
    db: Engine, frontend_assets: None
) -> None:
    with db.begin() as connection:
        ingest(connection, ROOT / "data/processed/n05")
    application = build_lab(db, ORIGIN, "service", 1200)
    with TestClient(application, base_url=ORIGIN) as client:
        path = "/api/orders/syn-order-000101/evidence?q=delivery%20delay"
        assert client.get(path).status_code == 401
        login(client)
        identity = client.get("/api/me").json()
        assert identity["user_id"] == "syn-actor-a-01"
        response = client.get(path)
        assert response.status_code == 200
        assert response.json()["order"]["region"] == "SG"
        assert response.json()["passages"]
        for row in response.json()["passages"]:
            assert row["region"] == "SG" and row["source_sha256"].startswith("sha256:")
        for path in ("/auth", "/workbench"):
            page = client.get(path)
            assert page.status_code == 200
            assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
            assert page.headers["cache-control"] == "no-store"
        logout = client.post(
            "/api/auth/logout",
            headers={"Origin": ORIGIN, "X-CSRF-Token": identity["csrf_token"]},
        )
        assert logout.status_code == 200
        assert logout.json() == {"logout_url": ORIGIN + "/auth"}
        assert client.get("/api/me").status_code == 401
        assert (
            client.get("/api/orders/syn-order-000101/evidence?q=delivery").status_code
            == 401
        )


def test_synthetic_analyst_login_does_not_bypass_order_role_boundary(
    db: Engine, frontend_assets: None
) -> None:
    application = build_lab(db, ORIGIN, "analyst", 1200)
    with TestClient(application, base_url=ORIGIN) as client:
        login(client)
        assert client.get("/api/me").json()["role"] == "analyst"
        result = client.get("/api/orders/syn-order-000553/evidence?q=delivery")
        assert result.status_code == 403
        assert result.json()["code"] == "FORBIDDEN"
        assert (
            client.get("/workbench", headers={"Host": "evil.test"}).status_code == 400
        )
