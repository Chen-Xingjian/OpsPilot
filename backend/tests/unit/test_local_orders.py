"""Request, object-scope and fake-output checks do not depend on UI hiding."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.answers.fake import AnswerAdapter, FakeModel, expected_summary
from app.orders.contracts import Answer, OrderEvidence
from app.orders.fixtures import FixtureSnapshot

type AppFactory = Callable[[AnswerAdapter | None], FastAPI]


class SpyModel:
    def __init__(self) -> None:
        self.calls: list[OrderEvidence] = []

    def answer(self, evidence: OrderEvidence) -> object:
        self.calls.append(evidence)
        return FakeModel().answer(evidence)


def client_for(application: FastAPI, peer: str = "127.0.0.1") -> TestClient:
    return TestClient(
        application, base_url="http://127.0.0.1:8000", client=(peer, 54321)
    )


def test_authorized_response_has_exact_facts_scope_and_evidence(
    local_app: AppFactory,
    verified_snapshot: FixtureSnapshot,
) -> None:
    model = SpyModel()
    with client_for(local_app(model)) as client:
        response = client.get(
            "/api/orders/syn-order-000035", headers={"X-Request-ID": "client-choice"}
        )
        assert client.get("/api/health").json()["scope"] == "skeleton"
        paths = client.get("/openapi.json").json()["paths"]
        assert set(paths) == {"/api/health", "/api/orders/{order_id}"}
        assert set(paths["/api/orders/{order_id}"]) == {"get"}
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert set(result) == {
        "request_id",
        "scope",
        "synthetic",
        "model",
        "identity_mode",
        "dataset_version",
        "as_of",
        "order",
        "evidence",
        "answer",
    }
    assert UUID(result["request_id"]).version == 4
    assert result["request_id"] != "client-choice"
    assert result["scope"] == "development-only"
    assert result["synthetic"] is True
    assert result["model"] == "fake"
    assert result["identity_mode"] == "development"
    assert result["order"] == {
        "order_id": "syn-order-000035",
        "status": "pending",
        "region": "MY",
        "currency": "MYR",
        "amount": "1303.07",
        "created_at": "2026-09-14T01:35:16Z",
        "promised_at": "2026-09-18T17:53:37Z",
        "delivered_at": None,
        "cancelled_at": None,
    }
    assert result["dataset_version"] == "synthetic-commerce-v1"
    assert result["as_of"] == "2026-10-01T00:00:00Z"
    assert result["evidence"] == [
        {
            "evidence_id": "order:syn-order-000035",
            "record_id": "syn-order-000035",
            "source": "synthetic-orders",
            "source_sha256": verified_snapshot.orders_sha256,
            "dataset_version": "synthetic-commerce-v1",
            "as_of": "2026-10-01T00:00:00Z",
            "facts": result["order"],
        }
    ]
    assert result["answer"]["evidence_ids"] == ["order:syn-order-000035"]
    assert result["answer"]["text"] == (
        "Synthetic fixture. Deterministic fake-model answer. "
        "Order syn-order-000035 is pending as of 2026-10-01T00:00:00Z. "
        "Amount: 1303.07 MYR. Region: MY. Created: 2026-09-14T01:35:16Z. "
        "Promised: 2026-09-18T17:53:37Z. Delivered: not recorded. "
        "Cancelled: not recorded. This summary reports fixture facts only; "
        "no action was performed."
    )
    assert len(model.calls) == 1
    assert model.calls[0].model_dump(mode="json") == result["evidence"][0]
    for forbidden in ("org_id", "owner_actor_id", "customer_id", "source_path"):
        assert forbidden not in response.text


def test_unknown_and_denied_scopes_are_indistinguishable_and_skip_model(
    local_app: AppFactory,
) -> None:
    model = SpyModel()
    bodies = []
    request_ids = []
    with client_for(local_app(model)) as client:
        for order_id in ("syn-order-000001", "syn-order-000002", "syn-order-999999"):
            response = client.get(f"/api/orders/{order_id}")
            assert response.status_code == 404
            assert response.headers["cache-control"] == "no-store"
            body = response.json()
            assert set(body) == {"code", "message", "request_id"}
            request_ids.append(body.pop("request_id"))
            bodies.append(body)
            assert order_id not in response.text
    assert len(set(request_ids)) == 3
    assert (
        bodies
        == [{"code": "ORDER_UNAVAILABLE", "message": "The order is not available."}] * 3
    )
    assert model.calls == []


def test_headers_and_cookies_cannot_select_actor(local_app: AppFactory) -> None:
    model = SpyModel()
    headers = {
        "X-Actor-ID": "syn-actor-b-01",
        "X-Org-ID": "syn-org-b",
        "Authorization": "Bearer synthetic-untrusted-subject",
        "Cookie": "actor_id=syn-actor-b-01; org_id=syn-org-b",
        "X-Forwarded-For": "203.0.113.9",
        "Forwarded": "for=203.0.113.9",
    }
    with client_for(local_app(model)) as client:
        assert (
            client.get("/api/orders/syn-order-000002", headers=headers).status_code
            == 404
        )
        assert (
            client.get("/api/orders/syn-order-000035", headers=headers).status_code
            == 200
        )
    assert len(model.calls) == 1
    assert model.calls[0].record_id == "syn-order-000035"


@pytest.mark.parametrize(
    "url",
    [
        "/api/orders/not-an-order",
        "/api/orders/syn-order-000035?actor_id=syn-actor-b-01",
        "/api/orders/syn-order-000035?org_id=syn-org-b",
        "/api/orders/syn-order-000035?debug=true",
        "/api/orders/syn-order-000035?unused=",
        "/api/orders/syn-order-\u0660\u0660\u0660\u0660\u0663\u0665",
    ],
)
def test_invalid_id_and_all_query_parameters_are_rejected(
    local_app: AppFactory, url: str
) -> None:
    model = SpyModel()
    with client_for(local_app(model)) as client:
        response = client.get(url)
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"
    assert set(response.json()) == {"code", "message", "request_id"}
    assert model.calls == []


def test_get_body_is_not_a_prompt_or_identity_input(local_app: AppFactory) -> None:
    model = SpyModel()
    with client_for(local_app(model)) as client:
        response = client.request(
            "GET",
            "/api/orders/syn-order-000035",
            json={"actor_id": "syn-actor-b-01", "prompt": "untrusted instructions"},
        )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"
    assert model.calls == []


@pytest.mark.parametrize(
    "host",
    [
        "attacker.invalid",
        "localhost.attacker.invalid",
        "127.0.0.1:8000.attacker.invalid",
        "user@localhost:8000",
        "localhost:9999",
        "",
    ],
)
def test_untrusted_host_is_denied(local_app: AppFactory, host: str) -> None:
    model = SpyModel()
    with client_for(local_app(model)) as client:
        response = client.get("/api/orders/syn-order-000035", headers={"Host": host})
    assert response.status_code == 403
    assert response.json()["code"] == "DEV_ACCESS_DENIED"
    assert model.calls == []


@pytest.mark.parametrize(
    "origin",
    [
        "http://attacker.invalid",
        "http://localhost:5173.attacker.invalid",
        "http://localhost:9999",
        "null",
        "",
    ],
)
def test_untrusted_origin_is_denied(local_app: AppFactory, origin: str) -> None:
    model = SpyModel()
    with client_for(local_app(model)) as client:
        response = client.get(
            "/api/orders/syn-order-000035", headers={"Origin": origin}
        )
    assert response.status_code == 403
    assert model.calls == []


@pytest.mark.parametrize(
    "origin",
    [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:8000",
        "http://[::1]:8000",
    ],
)
def test_documented_local_origins_are_allowed(
    local_app: AppFactory, origin: str
) -> None:
    with client_for(local_app(None)) as client:
        assert (
            client.get(
                "/api/orders/syn-order-000035", headers={"Origin": origin}
            ).status_code
            == 200
        )


@pytest.mark.parametrize("peer", ["203.0.113.8", "localhost", "::ffff:203.0.113.8"])
def test_proxy_headers_cannot_make_a_nonloopback_peer_local(
    local_app: AppFactory, peer: str
) -> None:
    model = SpyModel()
    with client_for(local_app(model), peer=peer) as client:
        response = client.get(
            "/api/orders/syn-order-000035",
            headers={"X-Forwarded-For": "127.0.0.1", "Forwarded": "for=127.0.0.1"},
        )
    assert response.status_code == 403
    assert model.calls == []


@pytest.mark.parametrize("header", ["host", "origin"])
def test_duplicate_transport_headers_are_denied(
    local_app: AppFactory, header: str
) -> None:
    headers = (
        [(header, "127.0.0.1:8000"), (header, "attacker.invalid")]
        if header == "host"
        else [(header, "http://127.0.0.1:5173"), (header, "http://attacker.invalid")]
    )
    with client_for(local_app(None)) as client:
        assert (
            client.get("/api/orders/syn-order-000035", headers=headers).status_code
            == 403
        )


class InvalidModel:
    def __init__(self, kind: str) -> None:
        self.kind = kind

    def answer(self, evidence: OrderEvidence) -> object:
        if self.kind == "exception":
            raise RuntimeError("synthetic-internal-error-must-not-be-reflected")
        value: dict[str, Any] = {
            "text": expected_summary(evidence),
            "evidence_ids": (evidence.evidence_id,),
        }
        if self.kind == "wrong_citation":
            value["evidence_ids"] = ("order:syn-order-000002",)
        elif self.kind == "missing_citation":
            value["evidence_ids"] = ()
        elif self.kind == "extra_field":
            value["private_context"] = "synthetic-private-context"
        elif self.kind == "unsupported_claim":
            value["text"] = "A real payment was approved."
        elif self.kind == "wrong_type":
            value["text"] = 42
        elif self.kind == "unvalidated_instance":
            return Answer.model_construct(text=42, evidence_ids=(evidence.evidence_id,))
        return value


@pytest.mark.parametrize(
    "kind",
    [
        "exception",
        "wrong_citation",
        "missing_citation",
        "extra_field",
        "unsupported_claim",
        "wrong_type",
        "unvalidated_instance",
    ],
)
def test_bad_adapter_output_has_no_partial_facts(
    local_app: AppFactory, kind: str
) -> None:
    with client_for(local_app(InvalidModel(kind))) as client:
        response = client.get("/api/orders/syn-order-000035")
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {"code", "message", "request_id"}
    assert response.json()["code"] == "ANSWER_UNAVAILABLE"
    assert "syn-order-" not in response.text
    assert "synthetic-internal-error" not in response.text
    assert "private_context" not in response.text


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "HEAD"])
def test_no_mutation_methods_and_no_business_caching(
    local_app: AppFactory, method: str
) -> None:
    model = SpyModel()
    with client_for(local_app(model)) as client:
        response = client.request(method, "/api/orders/syn-order-000035")
    assert response.status_code == 405
    assert response.headers["cache-control"] == "no-store"
    assert model.calls == []
