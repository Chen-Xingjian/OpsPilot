"""Atomic workbench reads retain live order, identity and passage boundaries."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event
from sqlalchemy.engine import Connection, ExecutionContext

from app.db import models as m

from .test_retrieval_security import (
    ALLOWED_SERVICE,
    FORBIDDEN_PASSAGE,
    headers,
)
from .test_retrieval_security import (
    retrieval as retrieval,
)
from .test_retrieval_security import (
    retrieval_api as retrieval_api,
)

PATH = "/api/orders/order-service-a/evidence?q=delivery"


def test_order_and_passages_share_one_authorization_transaction(
    retrieval_api: tuple[TestClient, Engine],
) -> None:
    client, engine = retrieval_api
    reads: list[str] = []
    transactions: list[Connection] = []
    record_transaction = transactions.append

    def observe(
        connection: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: ExecutionContext,
        executemany: bool,
    ) -> None:
        reads.append(statement)

    event.listen(engine, "before_cursor_execute", observe)
    event.listen(engine, "begin", record_transaction)
    try:
        response = client.get(PATH, headers=headers())
    finally:
        event.remove(engine, "before_cursor_execute", observe)
        event.remove(engine, "begin", record_transaction)
    assert response.status_code == 200
    assert len(transactions) == 1
    assert sum("FROM sessions" in statement for statement in reads) == 1
    body = response.json()
    assert body["identity"] == {
        "user_id": "service-a",
        "org_id": "org-a",
        "role": "service",
    }
    assert body["order"]["id"] == "order-service-a"
    assert body["order"]["amount"] == "123.45"
    assert {row["document_id"] for row in body["passages"]} == ALLOWED_SERVICE
    assert body["mode"] == "local_lexical_vector_baseline"
    assert body["generation_status"] == "not_run"
    assert response.headers["cache-control"] == "no-store"
    assert FORBIDDEN_PASSAGE not in response.text
    for field in ("token_hash", "csrf_hash", "session_id", "owner_user_id"):
        assert field not in response.text


def test_order_region_is_read_from_current_authorized_database_row(
    retrieval_api: tuple[TestClient, Engine],
) -> None:
    client, engine = retrieval_api
    with engine.begin() as connection:
        connection.execute(
            m.orders.update()
            .where(m.orders.c.id == "order-service-a")
            .values(region="MY", currency="MYR")
        )
    result = client.get(PATH, headers=headers()).json()
    assert result["order"]["region"] == "MY"
    assert {row["document_id"] for row in result["passages"]} == {"other-region"}
    assert all(row["region"] == "MY" for row in result["passages"])


@pytest.mark.parametrize(
    ("actor", "order_id", "status"),
    [
        ("service-a", "order-peer-a", 404),
        ("service-a", "order-service-b", 404),
        ("service-a", "nonexistent", 404),
        ("analyst-a", "order-analyst-a", 403),
    ],
)
def test_unauthorized_order_never_reaches_retrieval(
    retrieval_api: tuple[TestClient, Engine], actor: str, order_id: str, status: int
) -> None:
    client, engine = retrieval_api
    # The same response survives a missing index: order denial happens first.
    with engine.begin() as connection:
        connection.execute(m.policy_chunks.delete())
        connection.execute(m.retrieval_indexes.delete())
    result = client.get(
        f"/api/orders/{order_id}/evidence?q=delivery", headers=headers(actor)
    )
    assert result.status_code == status
    assert set(result.json()) == {"code", "message", "request_id"}


@pytest.mark.parametrize(
    "extra",
    [
        "&region=MY",
        "&org_id=org-b",
        "&user_id=service-b",
        "&role=admin",
        "&as_of=2027-01-01",
        "&index_id=other",
        "&q=duplicate",
        "&limit=0",
        "&limit=11",
    ],
)
def test_evidence_route_rejects_request_supplied_authority_and_duplicate_inputs(
    retrieval_api: tuple[TestClient, Engine], extra: str
) -> None:
    client, _ = retrieval_api
    response = client.get(PATH + extra, headers=headers())
    assert response.status_code == 422
    assert "order" not in response.json() and "passages" not in response.json()


def test_missing_session_transport_and_duplicate_cookie_fail_closed(
    retrieval_api: tuple[TestClient, Engine],
) -> None:
    client, _ = retrieval_api
    assert client.get(PATH).status_code == 401
    duplicate = headers()["Cookie"] + "; " + headers()["Cookie"]
    assert client.get(PATH, headers={"Cookie": duplicate}).status_code == 401
    for addition in ({"Host": "evil.test"}, {"Origin": "https://evil.test"}):
        assert client.get(PATH, headers={**headers(), **addition}).status_code == 400
    assert client.get("http://app.test" + PATH, headers=headers()).status_code == 400


def test_missing_index_returns_unavailable_without_partial_order(
    retrieval_api: tuple[TestClient, Engine],
) -> None:
    client, engine = retrieval_api
    with engine.begin() as connection:
        connection.execute(m.policy_chunks.delete())
        connection.execute(m.retrieval_indexes.delete())
    response = client.get(PATH, headers=headers())
    assert response.status_code == 503
    assert response.json()["code"] == "SERVICE_UNAVAILABLE"
    assert "order-service-a" not in response.text
