"""HTTP confirmation contracts against the actual session and transaction stores."""

from typing import Any

import pytest
from sqlalchemy import Engine, func, select

from app.db import models as m

from .test_agent_routes import (
    PARAMS,
)
from .test_agent_routes import (
    agent_client as agent_client,
)


def preview(agent_client: tuple[Any, ...]) -> tuple[str, dict[str, Any]]:
    client, store, headers = agent_client
    run_id = client.post("/api/agent/runs", params=PARAMS, headers=headers).json()[
        "run_id"
    ]
    assert client.get(f"/api/agent/runs/{run_id}/action").json()["status"] == "queued"
    claim = store.claim("http-preview")
    assert claim is not None
    store.run_claim(claim)
    response = client.post(
        f"/api/agent/runs/{run_id}/draft",
        params={
            "category": "delivery_follow_up",
            "summary": "Review this delayed synthetic delivery.",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return run_id, dict(response.json())


def test_http_preview_confirm_committed_and_same_result_retry(
    agent_client: tuple[Any, ...], db: Engine
) -> None:
    client, store, headers = agent_client
    run_id, draft = preview(agent_client)
    url = f"/api/agent/runs/{run_id}/confirm"
    params = {"draft_id": draft["draft_id"], "payload_hash": draft["payload_hash"]}
    guarded = {
        **headers,
        "X-Confirmation-Token": draft["confirmation_token"],
        "X-Idempotency-Key": "http-one",
    }
    response = client.post(url, params=params, headers=guarded)
    assert response.status_code == 202 and response.json()["ticket_id"] is None
    with db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.tickets)) == 0
    claim = store.claim("http-effect")
    assert claim is not None
    store.run_claim(claim)
    result = client.get(f"/api/agent/runs/{run_id}/action")
    assert result.status_code == 200 and result.json()["status"] == "committed"
    replay = client.post(url, params=params, headers=guarded)
    assert replay.status_code == 200 and replay.json() == result.json()
    assert result.json()["ticket_id"].startswith("ticket-")
    assert "confirmation_token" not in result.json()
    assert "summary" not in result.json()
    client.cookies.clear()
    assert client.get(f"/api/agent/runs/{run_id}/action").status_code == 401


@pytest.mark.parametrize(
    "boundary",
    [
        "origin",
        "csrf",
        "body",
        "identity_query",
        "duplicate_query",
        "duplicate_token",
        "duplicate_key",
        "missing_grant",
    ],
)
def test_confirmation_request_boundary_fails_without_job(
    agent_client: tuple[Any, ...], db: Engine, boundary: str
) -> None:
    client, _, headers = agent_client
    run_id, draft = preview(agent_client)
    params: Any = {"draft_id": draft["draft_id"], "payload_hash": draft["payload_hash"]}
    guarded: Any = {
        **headers,
        "X-Confirmation-Token": draft["confirmation_token"],
        "X-Idempotency-Key": "http-one",
    }
    kwargs: dict[str, Any] = {}
    expected = 422
    if boundary == "origin":
        guarded["Origin"] = "https://other.invalid"
        expected = 403
    elif boundary == "csrf":
        guarded["X-CSRF-Token"] = "0" * 64
        expected = 403
    elif boundary == "body":
        kwargs["json"] = {"confirmed": True}
        expected = 400
    elif boundary == "identity_query":
        params["user_id"] = "borrowed-actor"
    elif boundary == "duplicate_query":
        params = [*params.items(), ("draft_id", draft["draft_id"])]
    elif boundary == "duplicate_token":
        guarded = [
            *guarded.items(),
            ("X-Confirmation-Token", draft["confirmation_token"]),
        ]
    elif boundary == "duplicate_key":
        guarded = [*guarded.items(), ("X-Idempotency-Key", "another")]
    else:
        del guarded["X-Confirmation-Token"]
    response = client.post(
        f"/api/agent/runs/{run_id}/confirm", params=params, headers=guarded, **kwargs
    )
    assert response.status_code == expected, response.text
    assert response.headers["cache-control"] == "no-store"
    with db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.jobs)) == 1
        assert connection.scalar(select(func.count()).select_from(m.intents)) == 0
        assert connection.scalar(select(func.count()).select_from(m.tickets)) == 0


@pytest.mark.parametrize(
    "summary,category",
    [
        (" ", "delivery_follow_up"),
        (" leading", "delivery_follow_up"),
        ("line\nbreak", "delivery_follow_up"),
        ("x" * 501, "delivery_follow_up"),
        ("Refund this amount", "refund"),
    ],
)
def test_draft_payload_is_typed_exact_and_bounded(
    agent_client: tuple[Any, ...], db: Engine, summary: str, category: str
) -> None:
    client, _, headers = agent_client
    run_id, _ = preview(agent_client)
    response = client.post(
        f"/api/agent/runs/{run_id}/draft",
        params={"category": category, "summary": summary},
        headers=headers,
    )
    assert response.status_code == 422
    with db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.ticket_drafts)) == 1
