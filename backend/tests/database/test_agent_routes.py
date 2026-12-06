"""Actual PostgreSQL admission boundaries and safe public progress projections."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

from app.agent.store import RunStore
from app.auth.config import AuthConfig
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService
from app.config import Settings
from app.db import models as m
from app.main import create_app
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions

ORIGIN = "https://127.0.0.1:8443"
PARAMS = {
    "order_id": "syn-order-000101",
    "q": "Why is my delivery delayed?",
    "request_key": "route-example-1",
}


@pytest.fixture
def agent_client(db: Engine) -> Iterator[tuple[TestClient, RunStore, dict[str, str]]]:
    with db.begin() as connection:
        ingest(connection, SOURCE)
        tokens = _seed_lab_sessions(connection)
        token = tokens[("syn-org-a", "service")]
        csrf = digest("csrf:" + token)
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.token_hash == digest(token))
            .values(csrf_hash=digest(csrf))
        )
    store = SessionStore(db)
    config = AuthConfig(
        origin=ORIGIN,
        domain="https://synthetic.auth.ap-southeast-1.amazoncognito.com",
        client_id="syntheticclient",
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Synthetic",
        database_url=db.url.render_as_string(hide_password=False),
    )
    app = create_app(Settings("development"), auth_config=config, auth_store=store)
    with TestClient(app, base_url=ORIGIN) as client:
        client.cookies.set("__Host-opspilot-session", token)
        yield (
            client,
            RunStore(AuthorizationService(store)),
            {
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
            },
        )


def test_202_is_queued_not_a_committed_effect_and_progress_is_safe(
    agent_client: tuple[Any, ...], db: Engine
) -> None:
    client, store, headers = agent_client
    response = client.post("/api/agent/runs", params=PARAMS, headers=headers)
    assert response.status_code == 202, response.text
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["status"] == "queued"
    run_id = result["run_id"]
    repeated = client.post("/api/agent/runs", params=PARAMS, headers=headers)
    assert repeated.status_code == 202 and repeated.json()["run_id"] == run_id
    with db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.jobs)) == 1
        assert connection.scalar(select(func.count()).select_from(m.tickets)) == 0
    claim = store.claim("route-worker")
    assert claim is not None
    store.run_claim(claim)
    status = client.get(f"/api/agent/runs/{run_id}")
    assert status.status_code == 200
    assert status.json()["status"] == "waiting_confirmation"
    events = client.get(f"/api/agent/runs/{run_id}/events").json()["events"]
    assert {"route", "retrieve", "tool", "waiting_confirmation"} <= {
        event["kind"] for event in events
    }
    assert all(set(event) == {"sequence", "kind", "created_at"} for event in events)
    assert PARAMS["q"] not in str(events)
    assert PARAMS["order_id"] not in str(events)
    after = events[1]["sequence"]
    tail = client.get(f"/api/agent/runs/{run_id}/events", params={"after": after})
    assert tail.json()["events"] == [
        event for event in events if event["sequence"] > after
    ]
    assert client.get(f"/api/agent/runs/{run_id}/checkpoint").status_code == 404
    assert (
        client.post(f"/api/agent/runs/{run_id}/confirm", headers=headers).status_code
        == 422
    )
    with db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.confirmations)) == 0
        assert connection.scalar(select(func.count()).select_from(m.tickets)) == 0


@pytest.mark.parametrize(
    "extra",
    [
        "org_id=syn-org-b",
        "session_id=other",
        "as_of=2020-01-01",
        "max_steps=1000",
        "workflow=service_analysis",
        "q=duplicate",
        "request_key=duplicate",
    ],
)
def test_admission_rejects_authority_budget_or_ambiguous_query(
    agent_client: tuple[Any, ...], db: Engine, extra: str
) -> None:
    client, _, headers = agent_client
    response = client.post(
        "/api/agent/runs?order_id=syn-order-000101&q=delivery&request_key=one&" + extra,
        headers=headers,
    )
    assert response.status_code == 422
    with db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.runs)) == 0


def test_origin_csrf_body_and_login_are_required_before_queueing(
    agent_client: tuple[Any, ...], db: Engine
) -> None:
    client, _, headers = agent_client
    for bad_headers in (
        {},
        {"Origin": "https://foreign.invalid", "X-CSRF-Token": headers["X-CSRF-Token"]},
        {"Origin": ORIGIN},
        {"Origin": ORIGIN, "X-CSRF-Token": "0" * 64},
    ):
        response = client.post("/api/agent/runs", params=PARAMS, headers=bad_headers)
        assert response.status_code == 403
    assert (
        client.post(
            "/api/agent/runs",
            params=PARAMS,
            headers=headers,
            json={"order_id": "other"},
        ).status_code
        == 400
    )
    client.cookies.clear()
    assert (
        client.post("/api/agent/runs", params=PARAMS, headers=headers).status_code
        == 401
    )
    with db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.runs)) == 0


def test_cancel_admission_cannot_restart_or_grant_an_effect(
    agent_client: tuple[Any, ...], db: Engine
) -> None:
    client, store, headers = agent_client
    run_id = client.post("/api/agent/runs", params=PARAMS, headers=headers).json()[
        "run_id"
    ]
    url = f"/api/agent/runs/{run_id}/cancel"
    assert client.post(url, headers={"Origin": ORIGIN}).status_code == 403
    assert client.post(url + "?force=true", headers=headers).status_code == 422
    response = client.post(url, headers=headers)
    assert response.status_code == 202, response.text
    assert client.get(f"/api/agent/runs/{run_id}").json()["status"] == "cancelled"
    assert store.claim("after-cancellation") is None
    assert client.post(url, headers=headers).status_code == 202
    with db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.tickets)) == 0
