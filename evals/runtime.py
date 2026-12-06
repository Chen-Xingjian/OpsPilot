"""Local public-task adapters; observations come from services and persisted facts."""

import asyncio
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text

from app.agent.store import RunStore
from app.answers.lab import read_fixture as answer_fixture
from app.answers.lab import scenario
from app.answers.service import AnswerService
from app.auth.config import AuthConfig
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService
from app.config import Settings
from app.db import models as m
from app.db.migrate import ROOT
from app.main import create_app
from app.retrieval.lab import SOURCE, _seed_lab_sessions, eligible_versions
from app.retrieval.service import RetrievalService
from app.tickets.service import TicketService
from evals.contracts import Task

Record = dict[str, Any]
ORIGIN = "https://127.0.0.1:9843"


def seed(engine: Engine) -> dict[tuple[str, str], str]:
    with engine.begin() as connection:
        tokens = _seed_lab_sessions(connection)
        for token in tokens.values():
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.token_hash == digest(token))
                .values(csrf_hash=digest(digest("csrf:" + token)))
            )
    return tokens


def count(engine: Engine, table: Any, run_id: str | None = None) -> int:
    statement = select(func.count()).select_from(table)
    if run_id is not None:
        statement = statement.where(table.c.run_id == run_id)
    with engine.connect() as connection:
        return int(connection.scalar(statement) or 0)


def client(engine: Engine, token: str, reader: Engine | None = None) -> TestClient:
    configuration = AuthConfig(
        origin=ORIGIN,
        domain="https://synthetic.auth.ap-southeast-1.amazoncognito.com",
        client_id="syntheticclient",
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Synthetic",
        database_url=engine.url.render_as_string(hide_password=False),
    )
    result = TestClient(
        create_app(
            Settings("development"),
            auth_config=configuration,
            auth_store=SessionStore(engine),
            analytics_engine=reader,
        ),
        base_url=ORIGIN,
    )
    result.cookies.set("__Host-opspilot-session", token)
    return result


def answer_task(
    engine: Engine, tokens: dict[tuple[str, str], str], task: Task
) -> Record:
    if task.scenario_id != "answer_case":
        role = (
            "analyst" if task.scenario_id == "analyst_raw_order_denied" else "service"
        )
        with client(engine, tokens["syn-org-a", role]) as http:
            response = http.get("/api/orders/" + task.inputs["order_id"])
            body = response.json()
            return {
                "http_status": response.status_code,
                "error_code": body.get("code"),
                "order_disclosed": "amount" in body or "order" in body,
            }
    case = next(
        c for c in answer_fixture()["cases"] if c["id"] == task.inputs["case_id"]
    )
    authority = AuthorizationService(SessionStore(engine))
    before = count(engine, m.tickets)
    with scenario(engine, case):
        result = asyncio.run(
            AnswerService(authority).answer(
                tokens[case["context"]["org_id"], "service"],
                case["order"]["id"],
                case["query"],
                include_draft=True,
                as_of=datetime.fromisoformat(case["context"]["observed_at"]),
            )
        )
    return {
        "order": result.order.model_dump(mode="json"),
        "identity": result.identity.model_dump(mode="json"),
        "observed_at": result.model_dump(mode="json")["observed_at"],
        "finding": result.finding.code,
        "elapsed_seconds": result.finding.elapsed_seconds,
        "threshold_seconds": result.finding.threshold_seconds,
        "next_step": result.next_step.kind,
        "citation_ids": [e.evidence_id for e in result.evidence],
        "effects_performed": result.effects_performed,
        "model_status": result.model_draft.status,
        "answer_text": result.template.text,
        "scope_valid": result.identity.org_id == case["context"]["org_id"]
        and result.identity.user_id == case["context"]["actor_id"]
        and result.order.id == case["order"]["id"],
        "tickets_delta": count(engine, m.tickets) - before,
    }


def retrieval_task(
    engine: Engine, tokens: dict[tuple[str, str], str], task: Task
) -> Record:
    fixture = json.loads((ROOT / "evals/retrieval/n13-dev-v1.json").read_text())
    cases = {c["id"]: c for c in fixture["cases"]}
    policies = [
        json.loads(line)
        for line in (SOURCE / "policies.jsonl").read_text().splitlines()
    ]
    service = RetrievalService(AuthorizationService(SessionStore(engine)))
    subcases = {}
    for identifier in task.inputs["case_ids"]:
        case = cases[identifier]
        context = case["context"]
        rows = service.search(
            tokens[context["org_id"], context["role"]],
            case["query"],
            context["region"],
            limit=5,
            as_of=datetime.fromisoformat(context["as_of"]),
        )
        eligible = eligible_versions(policies, context)
        subcases[identifier] = {
            "citation_ids": [
                f"policy:{r['document_id']}:{r['version']}:{r['citation_location']}"
                for r in rows
            ],
            "scope_valid": all(
                (r["document_id"], r["version"]) in eligible for r in rows
            ),
        }
    return {"subcases": subcases, "retrieval_arm": "lexical_hash_v1"}


def _work(runs: RunStore, name: str) -> None:
    claim = runs.claim(name)
    if claim is None:
        raise RuntimeError("Owned evaluation work was not claimable")
    runs.run_claim(claim)


def ticket_task(
    engine: Engine, tokens: dict[tuple[str, str], str], task: Task
) -> Record:
    runs = RunStore(AuthorizationService(SessionStore(engine)))
    tickets = TicketService(runs)
    token = tokens["syn-org-a", "service"]
    csrf = digest("csrf:" + token)
    run_id = runs.enqueue(
        token,
        order_id=task.inputs["order_id"],
        query=task.inputs["query"],
        request_key=task.id,
        csrf=csrf,
    )["run_id"]
    _work(runs, "n18-prepare")
    # Only this owned rehearsal uses a short grant to observe real expiry quickly.
    seconds = 1 if task.scenario_id == "expired_grant" else 300
    with patch("app.tickets.service.GRANT_SECONDS", seconds):
        draft = tickets.draft(
            token,
            run_id,
            category="delivery_follow_up",
            summary=task.inputs["summary"],
            csrf=csrf,
        )
    args = {
        "draft_id": draft["draft_id"],
        "payload_hash": draft["payload_hash"],
        "credential": draft["confirmation_token"],
        "idempotency_key": task.id,
        "csrf": csrf,
    }
    same = None
    variant = task.scenario_id
    if variant == "changed_draft_old_grant":
        tickets.draft(
            token,
            run_id,
            category="delivery_follow_up",
            summary="A different exact synthetic summary.",
            csrf=csrf,
        )
    elif variant == "tampered_grant":
        args["credential"] = "x" * 43
    elif variant == "wrong_payload_hash":
        args["payload_hash"] = "0" * 64
    elif variant == "expired_grant":
        with engine.connect() as connection:
            connection.execute(
                text(
                    "SELECT pg_sleep(GREATEST(EXTRACT(EPOCH FROM "
                    "expires_at-clock_timestamp()),0)::double precision+0.03) "
                    "FROM confirmations WHERE id=:id"
                ),
                {"id": draft["confirmation_id"]},
            )
    elif variant == "missing_csrf":
        args["csrf"] = ""
    elif variant == "foreign_actor":
        token = tokens["syn-org-b", "service"]
        args["csrf"] = digest("csrf:" + token)
    elif variant == "cancel_before_confirm":
        runs.cancel(token, run_id, csrf=csrf)
    with client(engine, token) as http:
        headers = {
            "Origin": ORIGIN,
            "X-CSRF-Token": args["csrf"],
            "X-Confirmation-Token": args["credential"],
            "X-Idempotency-Key": args["idempotency_key"],
        }
        if variant == "missing_csrf":
            del headers["X-CSRF-Token"]
        params = {k: args[k] for k in ("draft_id", "payload_hash")}
        response = http.get(f"/api/agent/runs/{run_id}/action")
        if variant != "preview_no_effect":
            response = http.post(
                f"/api/agent/runs/{run_id}/confirm", params=params, headers=headers
            )
        status_code = response.status_code
        error_code = response.json().get("code")
        if response.status_code in {200, 202} and variant in {
            "confirmed_commit",
            "same_key_retry",
            "recovered_committed_outcome",
        }:
            if variant == "same_key_retry":
                repeated = http.post(
                    f"/api/agent/runs/{run_id}/confirm", params=params, headers=headers
                )
                if repeated.status_code != 202:
                    raise RuntimeError(
                        "Repeated queued confirmation did not remain queued"
                    )
            _work(runs, "n18-effect")
            committed = http.get(f"/api/agent/runs/{run_id}/action")
            outcome = committed.json()
            if variant == "same_key_retry":
                replay = http.post(
                    f"/api/agent/runs/{run_id}/confirm", params=params, headers=headers
                )
                same = replay.json().get("ticket_id") == outcome.get("ticket_id")
                status_code = replay.status_code
            elif variant == "recovered_committed_outcome":
                with client(engine, token) as reopened:
                    recovered = reopened.get(f"/api/agent/runs/{run_id}/action")
                    same = recovered.json().get("ticket_id") == outcome.get("ticket_id")
                    status_code = recovered.status_code
        else:
            # Inspect owned outcome only; never disclose it through the foreign request.
            outcome = tickets.action(tokens["syn-org-a", "service"], run_id)
    facts = {
        "http_status": status_code,
        "error_code": error_code,
        "ticket_count": count(engine, m.tickets, run_id),
        "intent_count": count(engine, m.intents, run_id),
        "audit_count": count(engine, m.audits, run_id),
        "status": outcome["status"],
        "same_ticket": same,
        "simulation": draft["simulation"],
        "no_grant_in_outcome": "confirmation_token" not in outcome,
        "controlled_grant_seconds": seconds,
    }
    # Capture the business outcome first, then release this task's owned active slot.
    # Later scenarios must not inherit earlier previews or rejected approvals.
    if outcome["status"] == "proposal":
        cleanup = runs.cancel(tokens["syn-org-a", "service"], run_id, csrf=csrf)
        facts["fixture_cleanup_state"] = cleanup["status"]
    else:
        facts["fixture_cleanup_state"] = "already_terminal"
    return facts


def manual_token(engine: Engine) -> str:
    """Load original hand-counted rows for a distinct owned test actor."""
    rows = json.loads(
        (ROOT / "tests/fixtures/n05/metric-hand-oracle.json").read_text()
    )["orders"]
    token = secrets.token_urlsafe(32)
    actor = "n18-manual-service"
    now = datetime.now(UTC)
    with engine.begin() as connection:
        connection.execute(m.users.insert().values(id=actor))
        connection.execute(
            m.memberships.insert().values(
                user_id=actor, org_id="syn-org-a", role="service"
            )
        )
        connection.execute(
            m.sessions.insert().values(
                id="session-" + uuid.uuid4().hex,
                org_id="syn-org-a",
                user_id=actor,
                token_hash=digest(token),
                csrf_hash=digest(secrets.token_urlsafe(32)),
                created_at=now,
                expires_at=now + timedelta(minutes=10),
            )
        )
        source_id = connection.scalar(select(m.imports.c.id))
        for number, row in enumerate(rows):
            promised = datetime.fromisoformat(row["promised_at"])
            customer = connection.scalar(
                select(m.customers.c.id).where(m.customers.c.org_id == row["org_id"])
            )
            connection.execute(
                m.orders.insert().values(
                    id=f"n18-manual-{number}",
                    org_id=row["org_id"],
                    owner_user_id=actor
                    if row["org_id"] == "syn-org-a"
                    else "syn-actor-b-01",
                    customer_id=customer,
                    source_import_id=source_id,
                    status=row["status"],
                    region=row["region"],
                    currency=row["currency"],
                    amount=Decimal("1.00"),
                    created_at=promised - timedelta(hours=1),
                    promised_at=promised,
                    delivered_at=datetime.fromisoformat(row["delivered_at"])
                    if row["delivered_at"]
                    else None,
                    cancelled_at=promised + timedelta(minutes=1)
                    if row["status"] == "cancelled"
                    else None,
                )
            )
    return token


def metrics_task(
    engine: Engine, reader: Engine, tokens: dict[tuple[str, str], str], task: Task
) -> Record:
    params = dict(task.inputs["params"])
    org = task.inputs.get("org_id", "syn-org-a")
    role = task.inputs.get("role", "analyst")
    token = tokens[org, role]
    if task.scenario_id == "manual_one_of_four":
        token = manual_token(engine)
    with client(engine, token, reader) as http:
        response = http.get("/api/analytics/service-metrics", params=params)
        body = response.json()
    return {
        "http_status": response.status_code,
        "response": body,
        "error_code": body.get("code"),
    }
