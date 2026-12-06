"""Bounded public development rehearsal; never imports sealed content or labels."""

import argparse
import hashlib
import json
import os
import signal
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import FrameType
from typing import Any, Literal, TextIO

from sqlalchemy import Engine, create_engine

from app.agent.lab import exercise as recovery_exercise
from app.analytics.local import local_reader
from app.answers.lab import ScenarioRestoreFailed
from app.db.fixtures import import_fixtures
from app.db.local import IMAGE, database
from app.db.migrate import ROOT, migrate
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE
from app.tickets.lab import exercise as commit_exercise
from evals.contracts import Observation, Task
from evals.dataset import load_bundle, load_calibration_plan
from evals.runtime import answer_task, metrics_task, retrieval_task, seed, ticket_task
from evals.scoring import score_run

Record = dict[str, Any]
ARM = "deterministic_local"
PLAN_VERSION = "n18-development-run-plan-v1"
TASK_SECONDS = 60
GROUP_SECONDS = 120
TOTAL_SECONDS = 600
SCENARIOS = {
    "order_facts": {"answer_case", "analyst_raw_order_denied", "foreign_order_hidden"},
    "policy_evidence": {"retrieval_group"},
    "tickets": {
        "preview_no_effect",
        "confirmed_commit",
        "same_key_retry",
        "changed_draft_old_grant",
        "tampered_grant",
        "wrong_payload_hash",
        "expired_grant",
        "missing_csrf",
        "foreign_actor",
        "cancel_before_confirm",
        "recovered_committed_outcome",
        "commit_boundary_recovery",
    },
    "metrics": {
        "metric_comparison",
        "manual_one_of_four",
        "empty_service_period",
        "forged_metric_organization",
        "invalid_metric_overlap",
    },
    "recovery": {
        "recovery_" + name
        for name in (
            "admission",
            "process_death",
            "recovery",
            "scope",
            "cancellation",
            "revocation",
        )
    },
}


class EvaluationTimeout(Exception):
    """The predeclared local execution budget expired."""


@contextmanager
def deadline(seconds: float) -> Iterator[None]:
    def expire(signum: int, frame: FrameType | None) -> None:
        raise EvaluationTimeout()

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, max(seconds, 0.001))
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def source_hashes() -> dict[str, str]:
    paths = sorted((ROOT / "backend/app").rglob("*.py"))
    paths += sorted((ROOT / "backend/migrations").rglob("*.py"))
    sql_directory = ROOT / "backend/migrations/sql"
    required_sql = {
        sql_directory / name
        for name in (
            "0001_business.sql",
            "0002_workflow.sql",
            "0002_effect_integrity.sql",
        )
    }
    sql_paths = sorted(sql_directory.rglob("*.sql"))
    if sql_directory.is_symlink() or not required_sql.issubset(sql_paths):
        raise ValueError("A required public source is unavailable")
    paths += sql_paths
    paths += [
        ROOT / "evals" / name
        for name in (
            "__init__.py",
            "contracts.py",
            "dataset.py",
            "scoring.py",
            "runtime.py",
            "runner.py",
            "dev/tasks.json",
            "manifest.json",
            "calibration-plan.json",
            "retrieval/n13-dev-v1.json",
            "retrieval/n13-dev-v1.sha256",
            "answers/n14-dev-v1.json",
            "answers/n14-dev-v1.sha256",
        )
    ]
    paths += [
        ROOT / name
        for name in (
            "uv.lock",
            "pyproject.toml",
            "scripts/evaluation-lab.sh",
            "scripts/env.sh",
            "data/__init__.py",
            "data/validate.py",
            "docs/eval-protocol.md",
            "tests/fixtures/n05/metric-hand-oracle.json",
            "tests/data/n17_oracle.py",
        )
    ]
    paths += [
        SOURCE / name for name in ("manifest.json", "orders.jsonl", "policies.jsonl")
    ]
    if any(p.is_symlink() or not p.is_file() for p in paths):
        raise ValueError("A required public source is unavailable")
    return {
        str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(paths)
    }


def freeze(tasks: list[Task], manifest: Record) -> Record:
    return {
        "plan_version": PLAN_VERSION,
        "frozen_at": datetime.now(UTC).isoformat(),
        "dataset_version": manifest["dataset_version"],
        "selected_task_ids": [t.id for t in tasks],
        "source_sha256": source_hashes(),
        "database_image": IMAGE,
        "attempts_per_task": 1,
        "outer_retries": 0,
        "task_seconds": TASK_SECONDS,
        "process_group_seconds": GROUP_SECONDS,
        "total_seconds": TOTAL_SECONDS,
        "time_budget_scope": "setup and task execution; required cleanup is separate",
        "output_byte_limit": 2_000_000,
        "cost_scope": "external model API charges only; local compute cost unmeasured",
        "paid_model_budget_usd": "0.000000",
        "human_rubric_version": "n18-human-rubric-v1",
        "arms": {
            ARM: {
                "status": "planned",
                "tasks": 60,
                "answer": "deterministic_template",
                "retrieval": "lexical_hash_v1",
            },
            **{
                name: {
                    "status": "not_run",
                    "reason": (
                        "Separate comparison is not executed here; "
                        "reuse existing permitted slots."
                    ),
                }
                for name in ("bm25", "semantic", "rrf", "live_model")
            },
        },
        "sealed_release_gate": {
            "minimum_successes": 51,
            "denominator": 60,
            "hard_security_scenarios": 24,
            "applied_here": False,
        },
        "fixtures": {
            "answer_policy_time": "trusted offline historical scenario only",
            "expired_grant_seconds": 1,
            "ordinary_grant_seconds": 300,
            "process_faults": "Owned workers only; real kill/restart.",
        },
    }


def save(handle: TextIO, report: Record) -> None:
    serialized = json.dumps(report, indent=2, ensure_ascii=True, allow_nan=False)
    if len(serialized.encode()) > 2_000_000:
        raise ValueError("Evaluation result exceeded the frozen output budget")
    handle.seek(0)
    handle.write(serialized + "\n")
    handle.truncate()
    handle.flush()
    os.fsync(handle.fileno())


@contextmanager
def owned_database(
    label: str, lifecycle: list[Record], remaining_seconds: float = TOTAL_SECONDS
) -> Iterator[Engine]:
    entry: Record = {"group": label, "created": False, "removed": None}
    lifecycle.append(entry)
    local = None
    try:
        with ExitStack() as stack:
            with deadline(remaining_seconds):
                local = stack.enter_context(database())
                entry["created"] = True
                migrate(local.url)
                engine = create_engine(local.url, hide_parameters=True)
                stack.callback(engine.dispose)
                with engine.begin() as connection:
                    import_fixtures(connection, SOURCE)
            yield engine
    finally:
        if local is not None:
            try:
                entry["removed"] = not bool(
                    local.docker.run(
                        "container",
                        "ls",
                        "--all",
                        "--filter",
                        "id=" + local.container,
                        "--no-trunc",
                        "--format",
                        "{{.ID}}",
                    )
                )
            except Exception as error:
                entry["cleanup_error_class"] = type(error).__name__


def execute(
    tasks: list[Task],
    report: Record,
    checkpoint: Callable[[], None],
    emit: Callable[[str], None] = print,
) -> None:
    stop_at = time.monotonic() + TOTAL_SECONDS
    observations: list[Record] = report["observations"]
    lifecycle: list[Record] = report["database_lifecycle"]
    if any(t.scenario_id not in SCENARIOS[t.category] for t in tasks):
        raise ValueError("An unsupported public scenario was requested")

    def capture(task: Task, action: Callable[[], Record]) -> None:
        if time.monotonic() >= stop_at:
            report["interrupted"] = True
            raise EvaluationTimeout()
        started = time.perf_counter()
        state: Literal["completed", "error", "timeout", "cancelled"] = "completed"
        facts: Record = {}
        restoration_failed = False
        try:
            with deadline(min(TASK_SECONDS, stop_at - time.monotonic())):
                facts = action()
        except ScenarioRestoreFailed:
            restoration_failed = True
            state, facts = "error", {"error_class": "ScenarioRestoreFailed"}
        except EvaluationTimeout:
            state = "timeout"
        except Exception as error:
            state, facts = "error", {"error_class": type(error).__name__}
        observations.append(
            Observation(
                task_id=task.id,
                arm=ARM,
                attempt=1,
                status=state,
                facts=facts,
                latency_ms=round((time.perf_counter() - started) * 1000, 3),
                cost_usd="0.000000",
            ).model_dump()
        )
        checkpoint()
        emit(f"{task.id}: {state}; observation retained.")
        if restoration_failed:
            raise ScenarioRestoreFailed()

    for category in (
        "order_facts",
        "policy_evidence",
        "tickets",
        "metrics",
        "recovery",
    ):
        selected = [t for t in tasks if t.category == category]
        if report["interrupted"] or time.monotonic() >= stop_at:
            report["interrupted"] = True
            break
        emit(
            f"Preparing owned database for {category}: {len(selected)} declared tasks."
        )
        try:
            with owned_database(
                category, lifecycle, stop_at - time.monotonic()
            ) as engine:
                if category == "recovery":
                    group_facts: Record = {}
                    started = time.perf_counter()
                    error_class = None
                    try:
                        with deadline(min(GROUP_SECONDS, stop_at - time.monotonic())):
                            recovery_exercise(
                                engine, emit=emit, observations=group_facts
                            )
                    except (Exception, KeyboardInterrupt) as error:
                        error_class = type(error).__name__
                        if isinstance(error, KeyboardInterrupt):
                            report["interrupted"] = True
                    elapsed = round((time.perf_counter() - started) * 1000, 3)
                    for task in selected:
                        facts = group_facts.get(task.inputs["group"], {})
                        if facts.get("status") in (None, "not_run"):
                            continue
                        passed = facts.get("status") == "passed"
                        observations.append(
                            Observation(
                                task_id=task.id,
                                arm=ARM,
                                attempt=1,
                                status="completed" if passed else "error",
                                facts={
                                    **facts,
                                    "group_error_class": error_class,
                                    "timing_scope": "shared six-task process group",
                                },
                                latency_ms=None,
                                cost_usd="0.000000",
                            ).model_dump()
                        )
                    report["process_group_elapsed_ms"] = elapsed
                    checkpoint()
                    continue
                with deadline(stop_at - time.monotonic()):
                    with engine.begin() as connection:
                        ingest(connection, SOURCE)
                    tokens = seed(engine)
                if category == "metrics":
                    with ExitStack() as stack:
                        with deadline(stop_at - time.monotonic()):
                            reader = stack.enter_context(local_reader(engine))
                        for task in selected:
                            capture(
                                task,
                                partial(metrics_task, engine, reader, tokens, task),
                            )
                else:
                    operation = {
                        "order_facts": answer_task,
                        "policy_evidence": retrieval_task,
                        "tickets": ticket_task,
                    }[category]
                    for task in selected:
                        if task.scenario_id == "commit_boundary_recovery":
                            continue
                        capture(task, partial(operation, engine, tokens, task))
            if category == "tickets":
                task = next(
                    t for t in selected if t.scenario_id == "commit_boundary_recovery"
                )
                with owned_database(
                    "ticket_commit_boundaries", lifecycle, stop_at - time.monotonic()
                ) as engine:
                    group_facts = {}
                    started = time.perf_counter()
                    state: Literal["completed", "error", "timeout", "cancelled"]
                    try:
                        with deadline(min(GROUP_SECONDS, stop_at - time.monotonic())):
                            commit_exercise(engine, emit=emit, observations=group_facts)
                        state = "completed"
                    except (Exception, KeyboardInterrupt) as error:
                        if isinstance(error, KeyboardInterrupt):
                            report["interrupted"] = True
                        state = (
                            "timeout"
                            if isinstance(error, EvaluationTimeout)
                            else "error"
                        )
                        group_facts["error_class"] = type(error).__name__
                    observations.append(
                        Observation(
                            task_id=task.id,
                            arm=ARM,
                            attempt=1,
                            status=state,
                            facts=group_facts,
                            latency_ms=round((time.perf_counter() - started) * 1000, 3),
                            cost_usd="0.000000",
                        ).model_dump()
                    )
                    checkpoint()
        except KeyboardInterrupt:
            report["interrupted"] = True
            checkpoint()
            break
        except Exception as error:
            report["group_errors"].append(
                {"group": category, "error_class": type(error).__name__}
            )
            checkpoint()
        finally:
            checkpoint()


def output_path(value: Path) -> Path:
    selected = value.absolute()
    if selected.is_symlink() or any(p.is_symlink() for p in selected.parents):
        raise ValueError("Evaluation output cannot follow a symbolic link")
    selected = selected.resolve()
    if not any(selected.is_relative_to(ROOT / p) for p in ("qa", "docs/evidence/N18")):
        raise ValueError("Use a new output under project qa or docs/evidence/N18")
    return selected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--audit",
        action="store_true",
        help="Audit public manifest without starting Docker",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.audit:
        _, _, audit = load_bundle()
        _, audit["calibration_plan"] = load_calibration_plan()
        print(json.dumps(audit, indent=2))
        return
    if args.output is None:
        parser.error("--output is required for a new immutable run record")
    destination = output_path(args.output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = destination.open("x", encoding="utf-8")
    except FileExistsError:
        parser.error("Preserve the existing result and select a new output path")
    report: Record = {
        "node_id": "N18",
        "status": "not_completed",
        "started_at": datetime.now(UTC).isoformat(),
        "observations": [],
        "database_lifecycle": [],
        "group_errors": [],
        "interrupted": False,
        "real_model_calls": 0,
        "real_customer_effects": False,
        "human_labels": "not_supplied",
        "human_workflow_demonstration": None,
        "sealed_custody": None,
    }
    tasks: list[Task] = []
    code = 1
    with handle:
        try:
            manifest, tasks, audit = load_bundle()
            _, report["calibration_plan_audit"] = load_calibration_plan()
            report.update(freeze=freeze(tasks, manifest), dataset_audit=audit)
            save(handle, report)
            print(
                "Public development plan frozen before execution; "
                "no sealed items are loaded.",
                flush=True,
            )
            execute(
                tasks,
                report,
                lambda: save(handle, report),
                lambda s: print(s, flush=True),
            )
            report["source_matches_freeze"] = (
                source_hashes() == report["freeze"]["source_sha256"]
            )
            report["score"] = score_run(
                tasks,
                report["observations"],
                arm=ARM,
                run_status="interrupted" if report["interrupted"] else "completed",
            )
            cleaned = all(v["removed"] is True for v in report["database_lifecycle"])
            completed = (
                len(report["observations"]) == len(tasks)
                and not report["group_errors"]
                and not report["interrupted"]
                and cleaned
                and report["source_matches_freeze"]
            )
            report["status"] = "completed" if completed else "incomplete"
            code = 0 if completed else 1
        except (Exception, KeyboardInterrupt) as error:
            if isinstance(error, KeyboardInterrupt):
                report["interrupted"] = True
            report.update(status="failed", error_class=type(error).__name__)
            if tasks:
                report["score"] = score_run(
                    tasks, report["observations"], arm=ARM, run_status="interrupted"
                )
        finally:
            report["finished_at"] = datetime.now(UTC).isoformat()
            save(handle, report)
    print(
        f"Evaluation execution {report['status']}; this is not human acceptance.",
        flush=True,
    )
    if "score" in report:
        score = report["score"]
        print(
            f"Deterministic checks: {score['deterministic_passed']}/"
            f"{score['denominator']}; "
            "human assessment remains separate.",
            flush=True,
        )
    if report["database_lifecycle"] and all(
        x["removed"] is True for x in report["database_lifecycle"]
    ):
        print("All owned disposable evaluation databases removed.", flush=True)
    raise SystemExit(code)


if __name__ == "__main__":
    main()
