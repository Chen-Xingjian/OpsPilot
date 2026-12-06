"""Actual process death immediately before/after atomic mock-ticket commit."""

import argparse
import hashlib
import json
import selectors
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, func, select

from app.agent.lab import child_environment, worker_once
from app.agent.store import RunStore
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService
from app.db import models as m
from app.db.fixtures import import_fixtures
from app.db.local import IMAGE, LocalDatabase, database
from app.db.migrate import ROOT, current, migrate
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions
from app.tickets.service import TicketService


def _facts(engine: Engine, run_id: str) -> dict[str, Any]:
    with engine.connect() as connection:
        counts = {
            name: connection.scalar(
                select(func.count()).select_from(table).where(table.c.run_id == run_id)
            )
            for name, table in {
                "tickets": m.tickets,
                "audits": m.audits,
                "intents": m.intents,
            }.items()
        }
        result = dict(
            connection.execute(select(m.results).where(m.results.c.run_id == run_id))
            .mappings()
            .one()
        )
        counts.update(
            result_status=result["status"],
            ticket_id=result["ticket_id"],
            audit_event_id=result["audit_event_id"],
            action_events=connection.scalar(
                select(func.count())
                .select_from(m.events)
                .where(
                    m.events.c.run_id == run_id, m.events.c.kind == "action_committed"
                )
            ),
            consumed=connection.scalar(
                select(func.count())
                .select_from(m.confirmations)
                .where(
                    m.confirmations.c.run_id == run_id,
                    m.confirmations.c.consumed_at.is_not(None),
                )
            ),
            run_status=connection.scalar(
                select(m.runs.c.status).where(m.runs.c.id == run_id)
            ),
        )
        if result["status"] == "committed":
            ticket = (
                connection.execute(
                    select(m.tickets).where(m.tickets.c.id == result["ticket_id"])
                )
                .mappings()
                .one()
            )
            audit = (
                connection.execute(
                    select(m.audits).where(m.audits.c.id == result["audit_event_id"])
                )
                .mappings()
                .one()
            )
            event = (
                connection.execute(
                    select(m.events).where(
                        m.events.c.run_id == run_id,
                        m.events.c.sequence == result["event_sequence"],
                    )
                )
                .mappings()
                .one()
            )
            assert (
                ticket["confirmation_id"]
                == audit["confirmation_id"]
                == result["confirmation_id"]
            )
            assert (
                audit["details"]["ticket_id"] == ticket["id"]
                and event["kind"] == "action_committed"
            )
        return counts


def exercise(
    engine: Engine,
    emit: Callable[[str], None] = print,
    observations: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Only execute on a freshly owned, migrated database with synthetic fixtures."""
    with engine.begin() as connection:
        ingest(connection, SOURCE)
        token = _seed_lab_sessions(connection)[("syn-org-a", "service")]
        csrf = digest("csrf:" + token)
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.token_hash == digest(token))
            .values(csrf_hash=digest(csrf))
        )
    runs = RunStore(AuthorizationService(SessionStore(engine)))
    service = TicketService(runs)
    if observations is None:
        observations = {}
    for phase in ("before_commit", "after_commit"):
        observations[phase] = {"status": "not_run"}
    for number, phase in enumerate(("before_commit", "after_commit"), 1):
        observations[phase] = {"status": "in_progress"}
        run_id = str(
            runs.enqueue(
                token,
                order_id="syn-order-000101",
                query="Why is my delivery delayed?",
                request_key=f"ticket-lab-{phase}",
                csrf=csrf,
            )["run_id"]
        )
        worker_once(engine, "ticket-prepare-worker")
        proposal = service.draft(
            token,
            run_id,
            category="delivery_follow_up",
            summary="Review the synthetic delayed delivery.",
            csrf=csrf,
        )
        args = {
            "draft_id": proposal["draft_id"],
            "payload_hash": proposal["payload_hash"],
            "credential": proposal["confirmation_token"],
            "idempotency_key": f"ticket-lab-{phase}",
            "csrf": csrf,
        }
        first = service.confirm(token, run_id, **args)
        assert (
            first == service.confirm(token, run_id, **args)
            and first["status"] == "queued"
        )
        before = _facts(engine, run_id)
        assert before["tickets"] == before["audits"] == before["consumed"] == 0
        process = subprocess.Popen(
            [sys.executable, "-m", "app.tickets.lab_worker", "--pause", phase],
            cwd=ROOT,
            env=child_environment(engine),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            assert process.stdout is not None
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=20):
                    raise TimeoutError("The worker did not reach the commit boundary")
                if process.stdout.readline().strip() != f"Paused {phase}.":
                    raise RuntimeError("The worker stopped before the commit boundary")
            process.kill()
            assert process.wait(timeout=5) == -9
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            if process.stdout is not None:
                process.stdout.close()
        after_kill = _facts(engine, run_id)
        if phase == "before_commit":
            assert (
                after_kill["tickets"]
                == after_kill["audits"]
                == after_kill["consumed"]
                == after_kill["action_events"]
                == 0
            )
            assert after_kill["result_status"] == "pending"
            # Natural database-clock expiry, not a manually shortened test lease.
            deadline = time.monotonic() + 15
            while True:
                with engine.connect() as connection:
                    live = connection.scalar(
                        select(func.count())
                        .select_from(m.jobs)
                        .where(
                            m.jobs.c.run_id == run_id,
                            m.jobs.c.status == "leased",
                            m.jobs.c.lease_until > func.clock_timestamp(),
                        )
                    )
                if not live:
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("The original action lease did not expire")
                time.sleep(0.1)
        else:
            assert (
                after_kill["tickets"]
                == after_kill["audits"]
                == after_kill["consumed"]
                == after_kill["action_events"]
                == 1
            )
            assert after_kill["result_status"] == "committed"
        worker_once(engine, "ticket-recovery-worker")
        final = _facts(engine, run_id)
        assert (
            final["tickets"]
            == final["audits"]
            == final["consumed"]
            == final["action_events"]
            == final["intents"]
            == 1
        )
        assert (
            final["result_status"] == "committed" and final["run_status"] == "completed"
        )
        replay = service.confirm(token, run_id, **args)
        assert (
            replay["status"] == "committed"
            and replay["ticket_id"] == final["ticket_id"]
        )
        assert _facts(engine, run_id) == final
        observations[phase] = {
            "status": "passed",
            "process_exit_code": -9,
            "before_execution": before,
            "after_kill": after_kill,
            "after_recovery": final,
            "same_committed_replay": True,
        }
        emit(
            f"{number}/2 {phase}: killed worker recovered; "
            "exactly one matching simulated ticket and audit."
        )
    return {
        "status": "passed",
        "scenarios": observations,
        "real_model_calls": 0,
        "real_customer_effects": False,
        "scope": (
            "Actual PostgreSQL with separate killed/restarted worker processes; "
            "explicit synthetic approvals use the domain service, "
            "not human acceptance or live identity proof."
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
        "node_id": "N16",
        "started_at": datetime.now(UTC).isoformat(),
        "status": "not_completed",
        "database_image": IMAGE,
        "owned_database_removed": None,
        "scenarios": {},
    }
    source_paths = sorted((ROOT / "backend/app/tickets").rglob("*.py")) + sorted(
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
            "Preparing an owned local database for the N16 atomic-ticket rehearsal.",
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
        print("N16 scenario checks passed; confirming cleanup.", flush=True)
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
