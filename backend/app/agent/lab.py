"""Owned local process-death rehearsal; no cloud, model or confirmed effect."""

import argparse
import hashlib
import json
import os
import secrets
import selectors
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select

from app.agent.contracts import Claim
from app.agent.store import RunStore
from app.auth.config import AuthConfig
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService
from app.config import Settings
from app.db import models as m
from app.db.fixtures import import_fixtures
from app.db.local import IMAGE, LocalDatabase, database
from app.db.migrate import ROOT, current, migrate
from app.main import create_app
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions

ORIGIN = "https://127.0.0.1:8443"
QUERY = "Why is my delivery delayed?"
ORDER = "syn-order-000101"


def child_environment(engine: Engine) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(ROOT / "backend") + os.pathsep + str(ROOT),
        "PYTHONUNBUFFERED": "1",
        "OPSPILOT_DATABASE_URL": engine.url.render_as_string(hide_password=False),
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
    }


def worker_once(engine: Engine, worker_id: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "app.worker", "--once", "--worker-id", worker_id],
        cwd=ROOT,
        env=child_environment(engine),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("The isolated worker process failed")


def wait_for_checkpoint(process: subprocess.Popen[str]) -> None:
    assert process.stdout is not None
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(timeout=20):
            raise TimeoutError("The worker did not persist a checkpoint in time")
        message = process.stdout.readline().strip()
    if message != "Checkpoint persisted; fault-injection pause active.":
        raise RuntimeError("The worker did not reach the declared interruption point")


def exercise(
    engine: Engine,
    emit: Callable[[str], None] = print,
    observations: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Only call against a fresh owned database with N05 fixtures already loaded."""
    with engine.begin() as connection:
        ingest(connection, SOURCE)
        tokens = _seed_lab_sessions(connection)
        token = tokens[("syn-org-a", "service")]
        csrf = digest("csrf:" + token)
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.token_hash == digest(token))
            .values(csrf_hash=digest(csrf))
        )
    authority = AuthorizationService(SessionStore(engine))
    store = RunStore(authority)
    configuration = AuthConfig(
        origin=ORIGIN,
        domain="https://synthetic.auth.ap-southeast-1.amazoncognito.com",
        client_id="syntheticclient",
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Synthetic",
        database_url=engine.url.render_as_string(hide_password=False),
    )
    application = create_app(
        Settings("development"), auth_config=configuration, auth_store=authority.store
    )
    headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
    params = {"order_id": ORDER, "q": QUERY, "request_key": "n15-lab-recovery"}
    if observations is None:
        observations = {}
    for name in (
        "admission",
        "process_death",
        "recovery",
        "scope",
        "cancellation",
        "revocation",
    ):
        observations[name] = {"status": "not_run"}
    observations["admission"] = {"status": "in_progress"}
    with TestClient(application, base_url=ORIGIN) as client:
        client.cookies.set("__Host-opspilot-session", token)
        queued = client.post("/api/agent/runs", params=params, headers=headers)
        assert queued.status_code == 202 and queued.json()["status"] == "queued"
        run_id = queued.json()["run_id"]
        duplicate = client.post("/api/agent/runs", params=params, headers=headers)
        assert duplicate.status_code == 202 and duplicate.json()["run_id"] == run_id
        observations["admission"] = {
            "status": "passed",
            "http_status": 202,
            "state": "queued",
            "same_request_same_run": True,
        }
        emit("1/6 Queued: HTTP 202; repeated submission uses the same run.")
        observations["process_death"] = {"status": "in_progress"}
        process = subprocess.Popen(
            [sys.executable, "-m", "app.agent.lab_worker"],
            cwd=ROOT,
            env=child_environment(engine),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            wait_for_checkpoint(process)
            with engine.connect() as connection:
                job = dict(
                    connection.execute(select(m.jobs).where(m.jobs.c.run_id == run_id))
                    .mappings()
                    .one()
                )
                checkpoints_before = int(
                    connection.scalar(
                        select(func.count())
                        .select_from(m.checkpoints)
                        .where(m.checkpoints.c.run_id == run_id)
                    )
                    or 0
                )
            observations["process_death"].update(
                persisted_checkpoints=checkpoints_before, lease_epoch=job["lease_epoch"]
            )
            assert checkpoints_before >= 1 and job["lease_epoch"] == 1
            assert store.claim("lab-competing-worker") is None
            process.kill()
            process.wait(timeout=5)
            assert process.returncode == -9
            observations["process_death"] = {
                "status": "passed",
                "exit_code": process.returncode,
                "persisted_checkpoints": checkpoints_before,
                "concurrent_claim_rejected": True,
            }
            emit(
                "2/6 Worker killed after a persisted checkpoint; "
                "another worker cannot steal a live lease."
            )
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            observations["process_death"]["exit_code"] = process.returncode
            if process.stdout:
                process.stdout.close()
        observations["recovery"] = {"status": "in_progress"}
        emit("Waiting for the database lease to expire (bounded, no clock override).")
        deadline = time.monotonic() + 20
        while True:
            with engine.connect() as connection:
                expired = connection.scalar(
                    select(m.jobs.c.lease_until <= func.clock_timestamp()).where(
                        m.jobs.c.id == job["id"]
                    )
                )
            if expired:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("The declared lease did not expire")
            time.sleep(0.1)
        worker_once(engine, "lab-recovery-worker")
        with engine.connect() as connection:
            recovered = dict(
                connection.execute(select(m.jobs).where(m.jobs.c.id == job["id"]))
                .mappings()
                .one()
            )
        assert recovered["lease_epoch"] == 2 and recovered["attempts"] == 2
        state = client.get(f"/api/agent/runs/{run_id}").json()["status"]
        assert state == "waiting_confirmation"
        stale = Claim(
            job_id=job["id"],
            run_id=run_id,
            worker_id=job["worker_id"],
            epoch=job["lease_epoch"],
            attempt=job["attempts"],
            exhausted=False,
        )
        assert not store.advance(stale)
        events = client.get(f"/api/agent/runs/{run_id}/events").json()["events"]
        kinds = [event["kind"] for event in events]
        assert kinds.count("route") == 1
        assert {"route", "retrieve", "tool", "waiting_confirmation"} <= set(kinds)
        assert all(set(event) == {"sequence", "kind", "created_at"} for event in events)
        assert QUERY not in json.dumps(events) and token not in json.dumps(events)
        observations["recovery"] = {
            "status": "passed",
            "final_state": state,
            "lease_epoch_before": 1,
            "lease_epoch_after": 2,
            "attempts": 2,
            "old_worker_rejected": True,
            "events": events,
            "route_persisted_once": True,
        }
        emit(
            "3/6 A new worker resumed persisted state; "
            "stale worker rejected; waiting for confirmation."
        )
        observations["scope"] = {"status": "in_progress"}
        client.cookies.set("__Host-opspilot-session", tokens[("syn-org-b", "service")])
        assert client.get(f"/api/agent/runs/{run_id}").status_code == 404
        assert client.get(f"/api/agent/runs/{run_id}/events").status_code == 404
        fresh_token, fresh_csrf = secrets.token_urlsafe(32), secrets.token_hex(32)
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
                    **{
                        **original,
                        "id": "session-" + uuid.uuid4().hex,
                        "token_hash": digest(fresh_token),
                        "csrf_hash": digest(fresh_csrf),
                    }
                )
            )
        client.cookies.set("__Host-opspilot-session", fresh_token)
        assert client.get(f"/api/agent/runs/{run_id}").status_code == 200
        assert client.get(f"/api/agent/runs/{run_id}/events").status_code == 404
        assert (
            client.post(
                "/api/agent/runs",
                params=params,
                headers={"Origin": ORIGIN, "X-CSRF-Token": fresh_csrf},
            ).status_code
            == 409
        )
        observations["scope"] = {
            "status": "passed",
            "foreign_status": 404,
            "foreign_events": 404,
            "new_owner_session_metadata": 200,
            "new_owner_session_events": 404,
            "new_session_repeat": 409,
        }
        emit(
            "4/6 Foreign access denied; a new login cannot reuse "
            "the original session's events or request."
        )
        client.cookies.set("__Host-opspilot-session", token)
        observations["cancellation"] = {"status": "in_progress"}
        queued2 = client.post(
            "/api/agent/runs",
            params={**params, "request_key": "n15-lab-cancel"},
            headers=headers,
        ).json()["run_id"]
        cancellation = client.post(f"/api/agent/runs/{queued2}/cancel", headers=headers)
        assert cancellation.status_code == 202
        assert client.get(f"/api/agent/runs/{queued2}").json()["status"] == "cancelled"
        worker_once(engine, "lab-after-cancel")
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    select(func.count())
                    .select_from(m.checkpoints)
                    .where(m.checkpoints.c.run_id == queued2)
                )
                == 0
            )
            assert (
                connection.scalar(
                    select(m.agent_runtime.c.steps_used).where(
                        m.agent_runtime.c.run_id == queued2
                    )
                )
                == 0
            )
        observations["cancellation"] = {
            "status": "passed",
            "state": "cancelled",
            "no_execution_after_cancel": True,
        }
        emit("5/6 Queued cancellation persisted; another worker does not execute it.")
        observations["revocation"] = {"status": "in_progress"}
        queued3 = client.post(
            "/api/agent/runs",
            params={**params, "request_key": "n15-lab-revoked"},
            headers=headers,
        ).json()["run_id"]
        assert authority.store.revoke(token, csrf)
        worker_once(engine, "lab-after-revocation")
        with engine.connect() as connection:
            assert (
                connection.scalar(select(m.runs.c.status).where(m.runs.c.id == queued3))
                == "failed"
            )
            effects = {
                name: int(
                    connection.scalar(select(func.count()).select_from(table)) or 0
                )
                for name, table in {
                    "tickets": m.tickets,
                    "confirmations": m.confirmations,
                    "resume_intents": m.intents,
                    "audit_events": m.audits,
                }.items()
            }
        assert all(value == 0 for value in effects.values())
        observations["revocation"] = {
            "status": "passed",
            "run_state": "failed",
            "effect_counts": effects,
        }
        emit(
            "6/6 Revoked authority stops queued execution; "
            "no approval or ticket was created."
        )
    return {
        "status": "passed",
        "scenarios": observations,
        "real_model_calls": 0,
        "effects_performed": False,
        "scope": (
            "Actual local PostgreSQL and separate killed/restarted Python workers; "
            "HTTP checks use the real in-process ASGI application with seeded "
            "synthetic sessions, not live Cognito or a browser."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = args.output.open("x", encoding="utf-8")
    except FileExistsError:
        parser.error("Preserve the existing result and choose a new output path")
    report: dict[str, Any] = {
        "node_id": "N15",
        "started_at": datetime.now(UTC).isoformat(),
        "status": "not_completed",
        "database_image": IMAGE,
        "owned_database_removed": None,
        "scenarios": {},
    }
    source_paths = sorted((ROOT / "backend/app/agent").rglob("*.py")) + sorted(
        (ROOT / "backend/app/worker").rglob("*.py")
    )
    report["source_sha256"] = {
        str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in source_paths
    }
    code = 1
    owned: LocalDatabase | None = None
    try:
        print(
            "Preparing an owned local database for the N15 recovery rehearsal.",
            flush=True,
        )
        with database() as local:
            owned = local
            migrate(local.url)
            engine = create_engine(local.url)
            try:
                with engine.begin() as connection:
                    report["import_counts"] = import_fixtures(connection, SOURCE)
                    report["schema_revision"] = current(connection)
                report.update(
                    exercise(
                        engine,
                        lambda message: print(message, flush=True),
                        report["scenarios"],
                    )
                )
            finally:
                engine.dispose()
        code = 0
        print("N15 scenario checks passed; confirming cleanup.", flush=True)
    except (Exception, KeyboardInterrupt) as error:
        report.update(status="failed", failure_type=type(error).__name__)
        for item in report["scenarios"].values():
            if item["status"] == "in_progress":
                item.update(status="failed", failure_type=type(error).__name__)
        print(
            f"Rehearsal stopped ({type(error).__name__}); inspect the retained result.",
            file=sys.stderr,
        )
    finally:
        if owned is not None:
            try:
                remaining = owned.docker.run(
                    "container",
                    "ls",
                    "--all",
                    "--filter",
                    "id=" + owned.container,
                    "--no-trunc",
                    "--format",
                    "{{.ID}}",
                )
                report["owned_database_removed"] = not bool(remaining)
            except Exception as cleanup_error:
                report["cleanup_error_type"] = type(cleanup_error).__name__
        if report["owned_database_removed"] is True:
            print("Owned disposable database removed.", flush=True)
        elif owned is not None:
            code = 1
            report["status"] = "failed"
            print("Owned database cleanup could not be confirmed.", file=sys.stderr)
        report["finished_at"] = datetime.now(UTC).isoformat()
        with handle:
            json.dump(report, handle, indent=2, ensure_ascii=True, default=str)
            handle.write("\n")
    raise SystemExit(code)


if __name__ == "__main__":
    main()
