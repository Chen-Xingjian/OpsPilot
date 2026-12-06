"""Real authorization, retrieval, model outcomes and durable run correlation."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

from app.agent.store import RunStore
from app.answers.contracts import DraftPlan
from app.answers.generation import GenerationRejected, GenerationResult
from app.answers.service import AnswerService
from app.auth.config import AuthConfig
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService
from app.config import Settings
from app.db import models as m
from app.main import create_app
from app.observability import Telemetry
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions
from app.retrieval.service import RetrievalService

ORIGIN = "https://127.0.0.1:8443"
ORDER = "syn-order-000101"
QUERY = "Why is my delivery delayed?"


class ControlledModel:
    model_id = "synthetic-PRIVATE_CANARY"

    def __init__(self, mode: str) -> None:
        self.mode = mode

    async def generate(self, context: dict[str, Any]) -> GenerationResult:
        if self.mode == "cancelled":
            raise asyncio.CancelledError("PRIVATE_CANARY")
        if self.mode == "timeout":
            await asyncio.wait_for(asyncio.sleep(1), timeout=0.005)
        if self.mode == "rejected":
            raise GenerationRejected()
        return GenerationResult(
            DraftPlan(
                claim_order=context["required_claim_ids"],
                style="concise",
                citation_ids=context["citation_ids"],
            ),
            self.model_id,
            23,
            11,
        )


@pytest.fixture
def prepared(db: Engine) -> tuple[AuthorizationService, str, str]:
    with db.begin() as connection:
        ingest(connection, SOURCE)
        token = _seed_lab_sessions(connection)[("syn-org-a", "service")]
        csrf = digest("csrf:" + token)
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.token_hash == digest(token))
            .values(csrf_hash=digest(csrf))
        )
    return AuthorizationService(SessionStore(db)), token, csrf


@pytest.mark.parametrize(
    "mode,status", [("generated", "ok"), ("timeout", "error"), ("rejected", "error")]
)
def test_model_usage_and_retrieval_are_correlated_without_context(
    prepared: tuple[AuthorizationService, str, str],
    mode: str,
    status: str,
) -> None:
    authorization, token, _ = prepared
    telemetry = Telemetry(rehearsal=True)
    try:
        service = AnswerService(authorization, ControlledModel(mode))
        with telemetry.span("http", "http.request", request_id="a" * 32) as request:
            result = asyncio.run(
                service.answer(
                    token,
                    ORDER,
                    QUERY,
                    include_draft=True,
                    as_of=datetime(2026, 10, 1, tzinfo=UTC),
                )
            )
            trace_id = request.trace_id
        assert result.model_draft.status == mode
        records = telemetry.snapshot()
        model = next(r for r in records if r["kind"] == "model")
        assert model["trace_id"] == trace_id and model["request_id"] == "a" * 32
        assert model["status"] == status
        assert model["attributes"]["invocation_kind"] == "rehearsal"
        assert model["attributes"]["attempted"] is True
        assert model["attributes"]["model_version"] == "custom-adapter"
        assert model["attributes"].get("input_tokens") == (
            23 if mode == "generated" else None
        )
        assert model["attributes"].get("output_tokens") == (
            11 if mode == "generated" else None
        )
        assert len([r for r in records if r["kind"] == "retrieval"]) == 2
        serialized = json.dumps(records)
        assert all(
            value not in serialized
            for value in (token, ORDER, "PRIVATE_CANARY", "syn-org-a")
        )
    finally:
        telemetry.close()


def test_http_run_identity_is_authorized_and_worker_new_trace_shares_run(
    prepared: tuple[AuthorizationService, str, str],
    db: Engine,
) -> None:
    authorization, token, csrf = prepared
    config = AuthConfig(
        origin=ORIGIN,
        domain="https://synthetic.auth.ap-southeast-1.amazoncognito.com",
        client_id="syntheticclient",
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Synthetic",
        database_url=db.url.render_as_string(hide_password=False),
    )
    telemetry = Telemetry(rehearsal=True)
    try:
        app = create_app(
            Settings("development"),
            auth_config=config,
            auth_store=authorization.store,
            telemetry=telemetry,
        )
        with TestClient(app, base_url=ORIGIN) as client:
            client.cookies.set("__Host-opspilot-session", token)
            response = client.post(
                "/api/agent/runs",
                params={
                    "order_id": ORDER,
                    "q": QUERY,
                    "request_key": "observability-1",
                },
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            )
            assert response.status_code == 202
            run_id = response.json()["run_id"]
            assert response.headers["x-opspilot-run-id"] == run_id
            request_trace = response.headers["x-opspilot-trace-id"]
            denied = client.post(
                "/api/agent/runs",
                params={
                    "order_id": "syn-order-000001",
                    "q": QUERY,
                    "request_key": "observability-denied",
                },
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            )
            assert (
                denied.status_code == 404 and "x-opspilot-run-id" not in denied.headers
            )
        store = RunStore(authorization)
        claim = store.claim("diagnostic-worker")
        assert claim is not None
        with telemetry.activate():
            store.run_claim(claim)
        records = telemetry.snapshot()
        worker = next(r for r in records if r["name"] == "agent.run")
        assert worker["run_id"] == run_id and worker["trace_id"] != request_trace
        assert worker["request_id"] is None
        assert any(r["kind"] == "tool" and r["run_id"] == run_id for r in records)
        assert all(
            value not in json.dumps(records)
            for value in (token, csrf, ORDER, "PRIVATE_CANARY")
        )
        with db.connect() as connection:
            assert connection.scalar(select(func.count()).select_from(m.tickets)) == 0
    finally:
        telemetry.close()


def test_actual_retrieval_span_retains_count_not_query_or_source(
    prepared: tuple[AuthorizationService, str, str],
) -> None:
    authorization, token, _ = prepared
    telemetry = Telemetry()
    try:
        with telemetry.activate():
            results = RetrievalService(authorization).order_evidence(
                token, ORDER, QUERY
            )
        record = telemetry.snapshot()[0]
        assert record["kind"] == "retrieval"
        assert record["attributes"]["result_count"] == len(results["passages"])
        assert ORDER not in json.dumps(record) and "PRIVATE_CANARY" not in json.dumps(
            record
        )
    finally:
        telemetry.close()


def test_model_cancellation_keeps_attempt_unknown_usage_and_propagates(
    prepared: tuple[AuthorizationService, str, str],
) -> None:
    authorization, token, _ = prepared
    telemetry = Telemetry(rehearsal=True)
    try:
        with pytest.raises(asyncio.CancelledError), telemetry.activate():
            asyncio.run(
                AnswerService(authorization, ControlledModel("cancelled")).answer(
                    token,
                    ORDER,
                    QUERY,
                    include_draft=True,
                    as_of=datetime(2026, 10, 1, tzinfo=UTC),
                )
            )
        model = next(r for r in telemetry.snapshot() if r["kind"] == "model")
        assert model["status"] == "cancelled"
        assert model["attributes"]["attempted"] is True
        assert model["attributes"]["invocation_kind"] == "rehearsal"
        assert "input_tokens" not in model["attributes"]
        assert "output_tokens" not in model["attributes"]
        assert "PRIVATE_CANARY" not in json.dumps(model)
    finally:
        telemetry.close()
