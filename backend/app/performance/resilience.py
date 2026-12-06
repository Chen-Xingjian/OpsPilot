"""Scoped fault and first/repeat retrieval evidence for an owned local database."""

import asyncio
import hashlib
import secrets
import time
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from scripts.release_gate import source_snapshot
from sqlalchemy import Engine, func, select

from app.agent.contracts import MAX_ACTIVE_RUNS, MAX_CONTEXT_UNITS, MAX_STEPS
from app.agent.store import RunStore
from app.answers.generation import (
    NOVA_DESTINATIONS,
    BedrockConfig,
    BedrockGenerator,
    GenerationResult,
    GenerationTimeout,
    GenerationUnavailable,
)
from app.answers.service import AnswerService
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService, AuthzError
from app.db import models as m
from app.db.migrate import ROOT, local_url
from app.observability import Telemetry
from app.observability.alerts import LocalAlertMonitor
from app.retrieval.config import CONFIG_SHA256, DEFAULT_INDEX_ID, MODEL
from app.retrieval.lab import FIXTURE_SHA256, read_fixture
from app.retrieval.service import RetrievalService, RetrievalUnavailable


class DeadlineRehearsal:
    """A real local timer expiration; no provider, billed usage or token estimate."""

    model_id = "local-n26-deadline-rehearsal-v1"

    async def generate(self, context: dict[str, Any]) -> GenerationResult:
        try:
            await asyncio.wait_for(asyncio.sleep(1), timeout=0.025)
        except TimeoutError:
            raise GenerationTimeout() from None
        raise AssertionError("The declared local deadline did not expire")


def reservation_boundary() -> dict[str, Any]:
    """Exercise the real pre-dispatch guard without dispatching a model process."""
    adapter = BedrockGenerator(
        BedrockConfig(
            enabled=True,
            authorization_reference="n26-local-reservation-rehearsal-only",
            approved_destination_regions=NOVA_DESTINATIONS,
            budget_usd="0.02000000",
            estimated_call_usd="0.01000000",
            max_calls=3,
        )
    )
    reserved: list[str] = []
    for _ in range(2):
        adapter._reserve_call()
        reserved.append(str(adapter.reserved_usd))
    rejected = False
    try:
        adapter._reserve_call()
    except GenerationUnavailable as error:
        rejected = not error.attempted
    return {
        "status": "passed"
        if rejected and adapter.reserved_usd == Decimal("0.02")
        else "failed",
        "basis": (
            "Synthetic pre-dispatch reservation; not actual charges or model calls"
        ),
        "configured_budget_usd": "0.02000000",
        "estimated_call_usd": "0.01000000",
        "reservation_sequence_usd": reserved,
        "next_reservation_rejected_before_dispatch": rejected,
        "reserved_usd_after_rejection": str(adapter.reserved_usd),
        "provider_calls": 0,
        "billing_alert": "not_run",
        "hard_account_billing_cap": False,
    }


def _passages(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            key: row[key]
            for key in (
                "document_id",
                "version",
                "citation_location",
                "content_sha256",
                "source_sha256",
            )
        }
        for row in rows
    ]


def cache_comparison(engine: Engine, token: str) -> dict[str, Any]:
    """Fresh service and connection pool, then one identical repeat; no OS flush."""
    local_url(engine.url.render_as_string(hide_password=False))
    case = read_fixture()["cases"][0]
    context = case["context"]
    observed = datetime.fromisoformat(context["as_of"])
    authority = AuthorizationService(SessionStore(engine))
    with authority._transaction(token) as (_, identity):
        if (identity.org_id, identity.role) != (context["org_id"], context["role"]):
            raise ValueError(
                "The declared retrieval comparison needs the fixture scope"
            )
    engine.dispose()
    service = RetrievalService(authority)
    samples: list[dict[str, Any]] = []
    for phase in ("fresh_service_and_connection_pool", "immediate_repeat"):
        started = time.perf_counter_ns()
        rows = service.search(token, case["query"], context["region"], as_of=observed)
        samples.append(
            {
                "phase": phase,
                "elapsed_ms": (time.perf_counter_ns() - started) / 1_000_000,
                "passages": _passages(rows),
            }
        )
    equal = samples[0]["passages"] == samples[1]["passages"]
    if not equal or not samples[0]["passages"]:
        raise ValueError(
            "The fixed retrieval pair changed outcomes or returned no evidence"
        )
    chosen = samples[0]["passages"][0]
    with engine.begin() as connection:
        old = connection.execute(
            select(m.policies.c.status).where(
                m.policies.c.document_id == chosen["document_id"],
                m.policies.c.version == chosen["version"],
            )
        ).scalar_one()
        connection.execute(
            m.policies.update()
            .where(
                m.policies.c.document_id == chosen["document_id"],
                m.policies.c.version == chosen["version"],
            )
            .values(status="draft")
        )
    try:
        after_withdrawal = service.search(
            token, case["query"], context["region"], as_of=observed
        )
        withdrawn_filtered = all(
            (r["document_id"], r["version"])
            != (chosen["document_id"], chosen["version"])
            for r in after_withdrawal
        )
    finally:
        with engine.begin() as connection:
            connection.execute(
                m.policies.update()
                .where(
                    m.policies.c.document_id == chosen["document_id"],
                    m.policies.c.version == chosen["version"],
                )
                .values(status=old)
            )
    with engine.begin() as connection:
        connection.execute(
            m.retrieval_indexes.update()
            .where(m.retrieval_indexes.c.id == DEFAULT_INDEX_ID)
            .values(config_sha256="0" * 64)
        )
    index_refused = False
    try:
        service.search(token, case["query"], context["region"], as_of=observed)
    except RetrievalUnavailable:
        index_refused = True
    finally:
        with engine.begin() as connection:
            connection.execute(
                m.retrieval_indexes.update()
                .where(m.retrieval_indexes.c.id == DEFAULT_INDEX_ID)
                .values(config_sha256=CONFIG_SHA256)
            )
    clone_token = secrets.token_urlsafe(32)
    clone_id = "session-" + uuid.uuid4().hex
    with engine.begin() as connection:
        original = dict(
            connection.execute(
                select(m.sessions).where(m.sessions.c.token_hash == digest(token))
            )
            .mappings()
            .one()
        )
        connection.execute(
            m.sessions.insert().values(
                **{**original, "id": clone_id, "token_hash": digest(clone_token)}
            )
        )
    revoked_refused = False
    try:
        service.search(clone_token, case["query"], context["region"], as_of=observed)
        with engine.begin() as connection:
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.id == clone_id)
                .values(revoked_at=func.clock_timestamp())
            )
        try:
            service.search(
                clone_token, case["query"], context["region"], as_of=observed
            )
        except AuthzError as error:
            revoked_refused = error.status_code == 401
    finally:
        with engine.begin() as connection:
            connection.execute(m.sessions.delete().where(m.sessions.c.id == clone_id))
    restored = (
        _passages(
            service.search(token, case["query"], context["region"], as_of=observed)
        )
        == samples[0]["passages"]
    )
    return {
        "status": "passed"
        if all((equal, withdrawn_filtered, index_refused, revoked_refused, restored))
        else "failed",
        "case_id": case["id"],
        "fixture_sha256": FIXTURE_SHA256,
        "query_sha256": hashlib.sha256(case["query"].encode()).hexdigest(),
        "scope": context,
        "index_id": DEFAULT_INDEX_ID,
        "config_sha256": CONFIG_SHA256,
        "embedding_model": MODEL,
        "samples": samples,
        "application_result_cache": "not_implemented",
        "cold_definition": (
            "Fresh RetrievalService and disposed connection pool; not "
            "cold process, PostgreSQL shared buffers or OS page cache. "
            "Ingestion and earlier load may have warmed them."
        ),
        "comparison_limit": (
            "One ordered pair; no statistical speedup, causal cache "
            "benefit or general latency claim."
        ),
        "same_ordered_evidence": equal,
        "withdrawn_policy_filtered": withdrawn_filtered,
        "index_version_change_refused": index_refused,
        "revoked_session_refused": revoked_refused,
        "restored_original_evidence": restored,
        "decision": (
            "No application result cache: the measured first/repeat behavior "
            "does not isolate cache benefit. Every request must revalidate "
            "live identity and policy/index versions. Reconsider only "
            "with authorized version-keyed bounded-cache evidence."
        ),
    }


def exercise(
    engine: Engine,
    token: str,
    csrf: str,
    application: FastAPI,
    *,
    origin: str,
    order_id: str,
) -> dict[str, Any]:
    """Run only after the owned workload's workers stop; preserve unrelated rows."""
    local_url(engine.url.render_as_string(hide_password=False))
    store = RunStore(AuthorizationService(SessionStore(engine)))
    records: dict[str, Any] = {"cache": cache_comparison(engine, token)}
    prefix = "n26-fault-" + uuid.uuid4().hex
    headers = {"Origin": origin, "X-CSRF-Token": csrf}
    query = "Why is my delivery delayed?"
    with engine.connect() as connection:
        before_tickets = int(
            connection.scalar(select(func.count()).select_from(m.tickets)) or 0
        )
    with TestClient(application, base_url=origin) as client:
        client.cookies.set("__Host-opspilot-session", token)
        queued: list[str] = []
        responses = []
        for index in range(MAX_ACTIVE_RUNS + 1):
            response = client.post(
                "/api/agent/runs",
                params={
                    "order_id": order_id,
                    "q": query,
                    "request_key": f"{prefix}-{index}",
                },
                headers=headers,
            )
            responses.append(
                {
                    "http_status": response.status_code,
                    "code": response.json().get("code"),
                }
            )
            if response.status_code == 202:
                queued.append(response.json()["run_id"])
        records["admission_429"] = {
            "status": "passed"
            if (
                len(queued) == MAX_ACTIVE_RUNS
                and responses[-1] == {"http_status": 429, "code": "ADMISSION_LIMIT"}
            )
            else "failed",
            "configured_active_limit_per_actor": MAX_ACTIVE_RUNS,
            "responses": responses,
            "transport": "in_process_ASGI_not_network_load",
        }
        cancellations = []
        for run_id in queued:
            response = client.post(f"/api/agent/runs/{run_id}/cancel", headers=headers)
            state = client.get(f"/api/agent/runs/{run_id}").json()["status"]
            cancellations.append({"http_status": response.status_code, "state": state})
        records["cancellation"] = {
            "status": "passed"
            if len(cancellations) == MAX_ACTIVE_RUNS
            and all(
                r == {"http_status": 202, "state": "cancelled"} for r in cancellations
            )
            else "failed",
            "outcomes": cancellations,
        }
    budget_records = []
    for field, value, expected in (
        ("steps_used", MAX_STEPS, "STEP_BUDGET_EXCEEDED"),
        ("context_units_used", MAX_CONTEXT_UNITS, "TOKEN_BUDGET_EXCEEDED"),
        ("deadline", func.clock_timestamp() - timedelta(seconds=1), "RUN_TIMEOUT"),
    ):
        run_id = store.enqueue(
            token,
            order_id=order_id,
            query=query,
            request_key=f"{prefix}-{field}",
            csrf=csrf,
        )["run_id"]
        with engine.begin() as connection:
            connection.execute(
                m.agent_runtime.update()
                .where(m.agent_runtime.c.run_id == run_id)
                .values(**{field: value})
            )
        claim = store.claim("n26-fault-worker")
        if claim is None or claim.run_id != run_id:
            raise ValueError(
                "A worker or unrelated queued job violated fault isolation"
            )
        store.run_claim(claim)
        with engine.connect() as connection:
            state = (
                connection.execute(
                    select(m.runs.c.status, m.agent_runtime.c.failure_code)
                    .join(m.agent_runtime, m.runs.c.id == m.agent_runtime.c.run_id)
                    .where(m.runs.c.id == run_id)
                )
                .mappings()
                .one()
            )
        budget_records.append(
            {
                "fault": field,
                "expected": expected,
                "actual": state["failure_code"],
                "state": state["status"],
                "passed": state["status"] == "failed"
                and state["failure_code"] == expected,
            }
        )
    records["durable_budgets"] = {
        "status": "passed" if all(r["passed"] for r in budget_records) else "failed",
        "injection": (
            "Owned database runtime counters/deadline; not a wall-clock "
            "wait for the normal 120-second deadline"
        ),
        "context_units_are_not_provider_tokens": True,
        "outcomes": budget_records,
    }
    monitor = LocalAlertMonitor(threshold=2)
    telemetry = Telemetry(
        "sha256:" + source_snapshot(ROOT)["tree_sha256"],
        observer=monitor.observe,
        rehearsal=True,
    )
    answer = AnswerService(store.authorization, DeadlineRehearsal())
    timed = []
    try:
        with telemetry.activate():
            for _ in range(2):
                result = asyncio.run(
                    answer.answer(token, order_id, query, include_draft=True, csrf=csrf)
                )
                timed.append(
                    {
                        "draft_status": result.model_draft.status,
                        "attempts": result.model_draft.attempts,
                        "elapsed_ms": result.model_draft.elapsed_ms,
                        "template_retained": bool(result.template.text),
                        "effects_performed": result.effects_performed,
                    }
                )
        telemetry.drain()
        alerts = monitor.snapshot()
        records["model_timeout_degradation"] = {
            "status": "passed"
            if all(
                r["draft_status"] == "timeout"
                and r["attempts"] == 1
                and r["template_retained"]
                and not r["effects_performed"]
                for r in timed
            )
            else "failed",
            "outcomes": timed,
            "provider_calls": 0,
            "timer_seconds": 0.025,
            "model_id": DeadlineRehearsal.model_id,
            "traces": telemetry.snapshot(),
        }
        records["local_failure_alert"] = {
            "status": "passed"
            if alerts["counters"]["delivery_successes"] >= 1
            else "failed",
            "snapshot": alerts,
            "real_cloud_delivery": "not_run",
        }
    finally:
        telemetry.close()
    records["reservation_guard"] = reservation_boundary()
    with engine.connect() as connection:
        after_tickets = int(
            connection.scalar(select(func.count()).select_from(m.tickets)) or 0
        )
    records["effects"] = {
        "status": "passed" if before_tickets == after_tickets else "failed",
        "tickets_before": before_tickets,
        "tickets_after": after_tickets,
    }
    return {
        "schema_version": "opspilot-n26-resilience-v1",
        "status": "passed"
        if all(r["status"] == "passed" for r in records.values())
        else "failed",
        "scope": (
            "Owned local fault injections; separate from performance "
            "workload denominators"
        ),
        "cases": records,
        "provider_calls": 0,
        "cloud_calls": 0,
        "external_notifications": 0,
    }
