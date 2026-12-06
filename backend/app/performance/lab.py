"""Bounded loopback HTTPS load with owned PostgreSQL and durable worker processes."""

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import os
import platform
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import FrameType
from typing import Any, cast

import httpx2 as httpx
import uvicorn
from fastapi import FastAPI
from scripts.release_gate import source_snapshot
from sqlalchemy import Engine, create_engine, func, select

from app.agent.contracts import (
    MAX_ACTIVE_RUNS,
    MAX_CONTEXT_UNITS,
    MAX_STEPS,
    RUN_SECONDS,
)
from app.agent.graph import GRAPH_VERSION
from app.auth.config import AuthConfig
from app.auth.store import SessionStore, digest
from app.auth.workbench_lab import LocalProvider, certificate
from app.config import Settings
from app.db import models as m
from app.db.fixtures import import_fixtures
from app.db.local import IMAGE, LocalDatabase, database
from app.db.migrate import ROOT, current, migrate
from app.main import create_app
from app.observability import Telemetry
from app.performance.measurement import Sample, model_cost_summary, summarize_samples
from app.retrieval.ingest import ingest

SOURCE = ROOT / "data/processed/n05"
QUERY = "What is the delivery status of my order?"
READ_COUNT = 200
READ_CONCURRENCY = 20
AGENT_COUNT = 60
AGENT_CONCURRENCY = 5
READ_WARMUP = 20
AGENT_WARMUP = 5
POLL_SECONDS = 0.1
TASK_SECONDS = RUN_SECONDS + 5
PHASE_SECONDS = 300
TERMINAL = frozenset({"completed", "failed", "cancelled", "waiting_confirmation"})


@dataclass(frozen=True)
class Actor:
    user_id: str
    order_id: str
    expected_amount: str
    token: str = field(repr=False)
    csrf: str = field(repr=False)


def fixture_plan() -> list[dict[str, str]]:
    """Freeze five existing service actors and delivered SG orders before measuring."""
    actors = [
        json.loads(line) for line in (SOURCE / "actors.jsonl").read_text().splitlines()
    ]
    orders = [
        json.loads(line) for line in (SOURCE / "orders.jsonl").read_text().splitlines()
    ]
    selected = []
    for actor in sorted(actors, key=lambda item: item["actor_id"]):
        if actor["org_id"] != "syn-org-a" or actor["role"] != "service":
            continue
        eligible = [
            order
            for order in orders
            if order["owner_actor_id"] == actor["actor_id"]
            and order["status"] == "delivered"
            and order["region"] == "SG"
        ]
        if eligible:
            order = min(eligible, key=lambda item: item["order_id"])
            selected.append(
                {
                    "user_id": actor["actor_id"],
                    "order_id": order["order_id"],
                    "expected_amount": order["amount"],
                }
            )
        if len(selected) == AGENT_CONCURRENCY:
            return selected
    raise ValueError("The fixed development workload lacks five eligible actors")


def seed_actors(engine: Engine, plan: list[dict[str, str]]) -> list[Actor]:
    """Create only expiring local synthetic sessions in the freshly owned database."""
    actors = []
    with engine.begin() as connection:
        now = cast(datetime, connection.scalar(select(func.clock_timestamp())))
        for item in plan:
            token, csrf = secrets.token_urlsafe(32), secrets.token_hex(32)
            connection.execute(
                m.sessions.insert().values(
                    id="session-" + uuid.uuid4().hex,
                    org_id="syn-org-a",
                    user_id=item["user_id"],
                    token_hash=digest(token),
                    csrf_hash=digest(csrf),
                    created_at=now,
                    expires_at=now + timedelta(minutes=30),
                )
            )
            actors.append(Actor(**item, token=token, csrf=csrf))
    return actors


def output_directory(value: Path) -> Path:
    path = value.absolute()
    if (
        path.parent != ROOT / "qa"
        or not path.name.startswith("n26-performance-")
        or any(item.is_symlink() for item in (path, *path.parents))
    ):
        raise ValueError("Use a new immediate qa/n26-performance-* directory")
    path.mkdir(mode=0o700)
    return path


def write_new(path: Path, value: object) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=True, allow_nan=False)
        stream.write("\n")


def protocol(plan: list[dict[str, str]], source: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "opspilot-local-performance-v1",
        "node_id": "N26",
        "frozen_at": datetime.now(UTC).isoformat(),
        "source": source,
        "fixture_manifest_sha256": hashlib.sha256(
            (SOURCE / "manifest.json").read_bytes()
        ).hexdigest(),
        "fixture_files_sha256": {
            name: hashlib.sha256((SOURCE / name).read_bytes()).hexdigest()
            for name in ("actors.jsonl", "orders.jsonl", "manifest.json")
        },
        "actors": plan,
        "query": QUERY,
        "read": {
            "samples": READ_COUNT,
            "concurrency": READ_CONCURRENCY,
            "warmup": READ_WARMUP,
            "target_p95_ms": 1000,
        },
        "agent": {
            "samples": AGENT_COUNT,
            "concurrency": AGENT_CONCURRENCY,
            "warmup": AGENT_WARMUP,
            "target_p95_ms": 20000,
            "completion_oracle": (
                "completed with four durable steps, informational finding, no ticket"
            ),
            "model": "deterministic rules and LangGraph; no model invocation",
        },
        "graph_version": GRAPH_VERSION,
        "attempts_per_task": 1,
        "http_timeout_seconds": 10,
        "agent_deadline_seconds": TASK_SECONDS,
        "phase_deadline_seconds": PHASE_SECONDS,
        "poll_seconds": POLL_SECONDS,
        "agent_budgets": {
            "steps": MAX_STEPS,
            "context_units": MAX_CONTEXT_UNITS,
            "time_seconds": RUN_SECONDS,
            "active_per_user": MAX_ACTIVE_RUNS,
        },
        "method": (
            "Closed loop fixed client lanes; warmups recorded separately; no retries"
        ),
        "scope": (
            "Local HTTPS, synthetic seeded sessions, "
            "real owned PG and five real worker processes"
        ),
        "limitations": [
            "Not live Cognito, cloud routing, billed cost or real-model latency",
            "Five delivered-order cases repeated; "
            "not a representative business distribution",
            "Client polling adds its interval and network scheduling "
            "to observed terminal latency",
            "Concurrent clients share the load-generator machine and loopback network",
        ],
    }


async def request(
    client: httpx.AsyncClient,
    method: str,
    route: str,
    calls: list[dict[str, Any]],
    **kwargs: Any,
) -> httpx.Response:
    began = time.perf_counter()
    record: dict[str, Any] = {
        "method": method,
        "route": route,
        "status_code": None,
        "started_at": datetime.now(UTC).isoformat(),
    }
    calls.append(record)
    try:
        response = await client.request(method, route, **kwargs)
        record.update(
            status_code=response.status_code,
            request_id=response.headers.get("x-opspilot-request-id"),
            trace_id=response.headers.get("x-opspilot-trace-id"),
            response_sha256=hashlib.sha256(response.content).hexdigest(),
        )
        return response
    except Exception as error:
        record["failure_type"] = type(error).__name__
        raise
    finally:
        record["duration_ms"] = (time.perf_counter() - began) * 1000


def status_outcome(status: int) -> str:
    if status == 429:
        return "rate_limited"
    if status in {408, 504}:
        return "timeout"
    return "failed"


async def read_sample(
    client: httpx.AsyncClient, actor: Actor, sample: dict[str, Any]
) -> None:
    response = await request(
        client, "GET", "/api/orders/" + actor.order_id, sample["http_calls"]
    )
    if response.status_code != 200:
        sample["outcome"] = status_outcome(response.status_code)
        return
    value = response.json()
    valid = (
        value.get("id") == actor.order_id
        and value.get("amount") == actor.expected_amount
        and value.get("status") == "delivered"
        and value.get("currency") == "SGD"
    )
    sample.update(outcome="success" if valid else "failed", business_oracle=valid)


async def agent_sample(
    client: httpx.AsyncClient, actor: Actor, sample: dict[str, Any]
) -> None:
    async with asyncio.timeout(TASK_SECONDS):
        response = await request(
            client,
            "POST",
            "/api/agent/runs",
            sample["http_calls"],
            params={
                "order_id": actor.order_id,
                "q": QUERY,
                "request_key": sample["sample_id"],
            },
        )
        if response.status_code != 202:
            sample["outcome"] = status_outcome(response.status_code)
            return
        run_id = response.json().get("run_id")
        if (
            not isinstance(run_id, str)
            or not run_id.startswith("run-")
            or len(run_id) != 36
        ):
            sample.update(outcome="failed", failure_type="InvalidRunIdentifier")
            return
        sample["run_id"] = run_id
        for _ in range(2500):
            response = await request(
                client, "GET", "/api/agent/runs/" + run_id, sample["http_calls"]
            )
            if response.status_code != 200:
                sample["outcome"] = status_outcome(response.status_code)
                return
            state = response.json().get("status")
            sample["final_state"] = state
            if state in TERMINAL:
                sample["outcome"] = (
                    "success"
                    if state == "completed"
                    else ("cancelled" if state == "cancelled" else "failed")
                )
                return
            await asyncio.sleep(POLL_SECONDS)
        raise TimeoutError("The bounded poll inventory was exhausted")


async def workload(
    origin: str,
    tls: ssl.SSLContext,
    actors: list[Actor],
    *,
    count: int,
    concurrency: int,
    kind: str,
    phase: str,
    operation: Callable[[httpx.AsyncClient, Actor, dict[str, Any]], Awaitable[None]],
    destination: dict[str, Any],
) -> None:
    """Preallocate the denominator; retain every incomplete/failed observation."""
    samples: list[dict[str, Any]] = [
        {
            "sample_id": f"n26-{kind}-{phase}-{i:03d}",
            "outcome": "not_run",
            "duration_ms": None,
            "http_calls": [],
            "actor_id": actors[i % concurrency % len(actors)].user_id,
            "order_id": actors[i % concurrency % len(actors)].order_id,
        }
        for i in range(count)
    ]
    destination.update(
        samples=samples,
        declared_concurrency=concurrency,
        observed_max_client_tasks=0,
        completed=False,
    )
    active = 0

    async def lane(index: int) -> None:
        nonlocal active
        actor = actors[index % len(actors)]
        async with httpx.AsyncClient(
            base_url=origin,
            verify=tls,
            trust_env=False,
            timeout=10,
            follow_redirects=False,
            headers={"Origin": origin, "X-CSRF-Token": actor.csrf},
            cookies={"__Host-opspilot-session": actor.token},
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
        ) as client:
            for i in range(index, count, concurrency):
                sample = samples[i]
                active += 1
                destination["observed_max_client_tasks"] = max(
                    active, destination["observed_max_client_tasks"]
                )
                began = time.perf_counter()
                sample["started_at"] = datetime.now(UTC).isoformat()
                try:
                    await operation(client, actor, sample)
                except (TimeoutError, httpx.TimeoutException) as error:
                    sample.update(outcome="timeout", failure_type=type(error).__name__)
                except asyncio.CancelledError:
                    sample.update(
                        outcome="cancelled", failure_type="HarnessPhaseInterrupted"
                    )
                    raise
                except Exception as error:
                    sample.update(outcome="failed", failure_type=type(error).__name__)
                finally:
                    sample["duration_ms"] = (time.perf_counter() - began) * 1000
                    sample["finished_at"] = datetime.now(UTC).isoformat()
                    active -= 1

    try:
        async with asyncio.timeout(PHASE_SECONDS):
            results = await asyncio.gather(
                *(lane(index) for index in range(concurrency)), return_exceptions=True
            )
            destination["lane_failures"] = [
                type(item).__name__
                for item in results
                if isinstance(item, BaseException)
            ]
        destination["completed"] = True
    except TimeoutError:
        destination["phase_timeout"] = True
    finally:
        destination["summary"] = summarize_samples(
            [
                Sample(sample["sample_id"], sample["outcome"], sample["duration_ms"])
                for sample in samples
            ],
            expected_count=count,
            target_p95_ms=1000 if kind == "read" else 20000,
        )


@contextmanager
def workers(url: str, records: list[dict[str, Any]]) -> Iterator[None]:
    processes: list[subprocess.Popen[bytes]] = []
    try:
        for i in range(AGENT_CONCURRENCY):
            process = subprocess.Popen(
                [sys.executable, "-m", "app.worker", "--worker-id", f"n26-worker-{i}"],
                cwd=ROOT,
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "PYTHONPATH": f"{ROOT / 'backend'}:{ROOT}",
                    "OPSPILOT_DATABASE_URL": url,
                    "OPSPILOT_ENV": "development",
                    "LANGSMITH_TRACING": "false",
                    "LANGCHAIN_TRACING_V2": "false",
                    "AWS_EC2_METADATA_DISABLED": "true",
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            processes.append(process)
            records.append(
                {
                    "worker_id": f"n26-worker-{i}",
                    "pid": process.pid,
                    "exit_code": None,
                    "stopped": False,
                }
            )
        yield
    finally:
        for process, record in zip(processes, records, strict=True):
            record["running_before_shutdown"] = process.poll() is None
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    record["forced_stop"] = True
            record.update(
                exit_code=process.returncode, stopped=process.poll() is not None
            )


@contextmanager
def server(
    application: FastAPI, listener: socket.socket, cert: Path, key: Path
) -> Iterator[None]:
    instance = uvicorn.Server(
        uvicorn.Config(
            application,
            host="127.0.0.1",
            port=listener.getsockname()[1],
            ssl_certfile=str(cert),
            ssl_keyfile=str(key),
            access_log=False,
            proxy_headers=False,
            log_level="error",
            timeout_graceful_shutdown=10,
        )
    )
    thread = threading.Thread(
        target=instance.run, kwargs={"sockets": [listener]}, daemon=True
    )
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not instance.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("The owned HTTPS server did not become ready")
            time.sleep(0.02)
        yield
    finally:
        instance.should_exit = True
        thread.join(timeout=15)
        if thread.is_alive():
            instance.force_exit = True
            thread.join(timeout=3)
        if thread.is_alive():
            raise RuntimeError("The owned HTTPS server did not stop")


def verify_agent_results(engine: Engine, phases: dict[str, Any]) -> None:
    """Check terminal database facts independently of the HTTP status label."""
    with engine.connect() as connection:
        for phase in phases.values():
            for sample in phase.get("samples", []):
                run_id = sample.get("run_id")
                if run_id is None:
                    continue
                row = (
                    connection.execute(
                        select(
                            m.runs.c.status,
                            m.agent_runtime.c.steps_used,
                            m.agent_runtime.c.context_units_used,
                            m.agent_runtime.c.model_tokens_used,
                            m.agent_runtime.c.failure_code,
                            m.agent_runtime.c.context,
                            m.jobs.c.attempts,
                            m.jobs.c.status.label("job_status"),
                        )
                        .join(m.agent_runtime, m.agent_runtime.c.run_id == m.runs.c.id)
                        .join(m.jobs, m.jobs.c.run_id == m.runs.c.id)
                        .where(m.runs.c.id == run_id)
                    )
                    .mappings()
                    .one()
                )
                facts = dict(row)
                facts.pop("context")
                checkpoint = connection.scalar(
                    select(m.checkpoints.c.state)
                    .where(m.checkpoints.c.run_id == run_id)
                    .order_by(m.checkpoints.c.step_key.desc())
                    .limit(1)
                )
                facts["finding_code"] = (
                    checkpoint.get("finding_code") if checkpoint else None
                )
                sample["database_facts"] = facts
                valid = (
                    facts["status"] == "completed"
                    and facts["job_status"] == "completed"
                    and facts["steps_used"] == 4
                    and facts["model_tokens_used"] == 0
                    and facts["failure_code"] is None
                    and facts["finding_code"] == "informational"
                    and facts["attempts"] == 1
                    and facts["context_units_used"] <= MAX_CONTEXT_UNITS
                )
                sample["business_oracle"] = valid
                if sample["outcome"] == "success" and not valid:
                    sample.update(
                        outcome="failed", failure_type="DatabaseOracleMismatch"
                    )
            phase["summary"] = summarize_samples(
                [
                    Sample(s["sample_id"], s["outcome"], s["duration_ms"])
                    for s in phase.get("samples", [])
                ],
                expected_count=AGENT_WARMUP if phase.get("warmup") else AGENT_COUNT,
                target_p95_ms=20000,
            )


def run_load(
    engine: Engine,
    origin: str,
    tls: ssl.SSLContext,
    actors: list[Actor],
    report: dict[str, Any],
) -> None:
    report["workloads"] = {
        "read_warmup": {},
        "read_measured": {},
        "agent_warmup": {"warmup": True},
        "agent_measured": {},
    }
    phases = report["workloads"]
    for kind, count, concurrency, phase, operation in (
        ("read", READ_WARMUP, READ_CONCURRENCY, "warmup", read_sample),
        ("read", READ_COUNT, READ_CONCURRENCY, "measured", read_sample),
        ("agent", AGENT_WARMUP, AGENT_CONCURRENCY, "warmup", agent_sample),
        ("agent", AGENT_COUNT, AGENT_CONCURRENCY, "measured", agent_sample),
    ):
        print(
            f"Running {kind} {phase}: {count} samples, {concurrency} client lanes.",
            flush=True,
        )
        asyncio.run(
            workload(
                origin,
                tls,
                actors,
                count=count,
                concurrency=concurrency,
                kind=kind,
                phase=phase,
                operation=operation,
                destination=phases[kind + "_" + phase],
            )
        )
    verify_agent_results(
        engine, {key: value for key, value in phases.items() if key.startswith("agent")}
    )
    with engine.connect() as connection:
        report["effects"] = {
            name: int(connection.scalar(select(func.count()).select_from(table)) or 0)
            for name, table in {
                "tickets": m.tickets,
                "confirmations": m.confirmations,
                "intents": m.intents,
            }.items()
        }
    report["costs"] = model_cost_summary(
        [],
        task_outcomes={
            sample["sample_id"]: sample["outcome"]
            for sample in phases["agent_measured"]["samples"]
        },
        workload_id="n26-local-deterministic-workflow",
    )
    if any(report["effects"].values()):
        raise RuntimeError("Read-only load unexpectedly created effects")


def local_passed(report: dict[str, Any]) -> bool:
    """Execution completion cannot turn failed targets or an exited worker green."""
    phases = report.get("workloads", {})
    if set(phases) != {
        "read_warmup",
        "read_measured",
        "agent_warmup",
        "agent_measured",
    }:
        return False
    for name, phase in phases.items():
        if not phase.get("completed") or phase.get("lane_failures"):
            return False
        summary = phase.get("summary", {})
        if summary.get("success_fraction") != 1:
            return False
        if name.endswith("measured") and summary.get("target_met") is not True:
            return False
    records = report.get("workers", [])
    return (
        len(records) == AGENT_CONCURRENCY
        and all(
            r.get("exit_code") == 0
            and r.get("running_before_shutdown")
            and not r.get("forced_stop")
            and r.get("stopped")
            for r in records
        )
        and report.get("resilience", {}).get("status") == "passed"
        and report.get("effects") == {"tickets": 0, "confirmations": 0, "intents": 0}
    )


def interrupt(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        output = output_directory(args.output)
    except (OSError, ValueError):
        print(
            "Use a new owned qa/n26-performance-* directory; "
            "existing results are preserved.",
            file=sys.stderr,
        )
        return 3
    source = source_snapshot(ROOT)
    plan = fixture_plan()
    write_new(output / "protocol.json", protocol(plan, source))
    report: dict[str, Any] = {
        "node_id": "N26",
        "started_at": datetime.now(UTC).isoformat(),
        "status": "not_completed",
        "workers": [],
        "declared_denominators": {
            "read_measured": READ_COUNT,
            "agent_measured": AGENT_COUNT,
            "read_warmup": READ_WARMUP,
            "agent_warmup": AGENT_WARMUP,
        },
        "local_workload_passed": None,
        "owned_database_removed": None,
        "owned_certificate_removed": None,
        "real_model_calls": 0,
        "cloud_account_calls": 0,
        "environment": {
            "python": platform.python_version(),
            "os": platform.platform(),
            "architecture": platform.machine(),
            "cpu_count": os.cpu_count(),
            "database_image": IMAGE,
            "versions": {
                name: importlib.metadata.version(name)
                for name in (
                    "fastapi",
                    "uvicorn",
                    "httpx2",
                    "psycopg",
                    "sqlalchemy",
                    "langgraph",
                )
            },
            "api_processes": 1,
            "worker_processes": AGENT_CONCURRENCY,
            "network": (
                "HTTPS loopback; shared host with generator; no proxy; "
                "certificate explicitly trusted only by this client"
            ),
            "database_pool": {"size": 5, "max_overflow": 10, "timeout_seconds": 5},
        },
    }
    local: LocalDatabase | None = None
    temporary: str | None = None
    telemetry: Telemetry | None = None
    code = 1
    previous = signal.signal(signal.SIGTERM, interrupt)
    try:
        with (
            tempfile.TemporaryDirectory(prefix="opspilot-n26-") as temporary,
            database() as local,
        ):
            print(
                "Owned performance database ready; "
                "applying frozen migrations and fixtures.",
                flush=True,
            )
            report["environment"]["database_version"] = local.version
            migrate(local.url)
            engine = create_engine(
                local.url,
                hide_parameters=True,
                pool_timeout=5,
                connect_args={"hostaddr": "127.0.0.1", "connect_timeout": 5},
            )
            try:
                with engine.begin() as connection:
                    report["import_counts"] = import_fixtures(connection, SOURCE)
                    report["ingest"] = ingest(connection, SOURCE)
                    report["schema_revision"] = current(connection)
                actors = seed_actors(engine, plan)
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    listener.listen(128)
                    origin = f"https://127.0.0.1:{listener.getsockname()[1]}"
                    report["environment"]["origin"] = origin
                    configuration = AuthConfig(
                        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Local",
                        client_id="localperformance",
                        domain="https://local-performance.auth.ap-southeast-1.amazoncognito.com",
                        origin=origin,
                        database_url=local.url,
                    )
                    telemetry = Telemetry(
                        "sha256:" + source["tree_sha256"],
                        origin=origin,
                        rehearsal=True,
                        max_records=4096,
                    )
                    application = create_app(
                        Settings("development", False),
                        auth_config=configuration,
                        auth_store=SessionStore(engine),
                        auth_provider=LocalProvider(
                            configuration, "n26-unused-local-subject"
                        ),
                        auth_mode="local_rehearsal",
                        telemetry=telemetry,
                    )
                    cert, key = certificate(Path(temporary))
                    tls = ssl.create_default_context(cafile=str(cert))
                    with (
                        server(application, listener, cert, key),
                        workers(local.url, report["workers"]),
                    ):
                        run_load(engine, origin, tls, actors, report)
                    report["owned_server_stopped"] = True
                from app.performance.resilience import exercise

                print(
                    "Running isolated boundary and retrieval reuse checks "
                    "after stopping workers.",
                    flush=True,
                )
                report["resilience"] = exercise(
                    engine,
                    actors[0].token,
                    actors[0].csrf,
                    application,
                    origin=origin,
                    order_id=actors[0].order_id,
                )
            finally:
                engine.dispose()
        report["status"] = "completed"
        report["local_workload_passed"] = local_passed(report)
        code = 0 if report["local_workload_passed"] else 2
    except (Exception, KeyboardInterrupt) as error:
        report.update(status="failed", failure_type=type(error).__name__)
        print(
            f"Performance rehearsal stopped ({type(error).__name__}); "
            "raw observations retained.",
            file=sys.stderr,
        )
    finally:
        signal.signal(signal.SIGTERM, previous)
        if telemetry is not None:
            telemetry.drain()
            report["http_traces"] = telemetry.snapshot()
            report["telemetry_health"] = telemetry.health()
            telemetry.close()
        report["owned_certificate_removed"] = (
            temporary is not None and not Path(temporary).exists()
        )
        if local is not None:
            try:
                report["owned_database_removed"] = not bool(
                    local.docker.run(
                        "container",
                        "ls",
                        "--all",
                        "--filter",
                        f"id={local.container}",
                        "--quiet",
                    )
                )
            except Exception as error:
                report["cleanup_failure_type"] = type(error).__name__
        report["source_unchanged"] = source_snapshot(ROOT) == source
        if (
            not report["source_unchanged"]
            or not report["owned_database_removed"]
            or not report["owned_certificate_removed"]
            or any(not record["stopped"] for record in report["workers"])
        ):
            report["status"] = "failed"
            code = 1
        report["finished_at"] = datetime.now(UTC).isoformat()
        write_new(output / "summary.json", report)
        print(
            "Owned performance resources removed."
            if report["owned_database_removed"]
            else "Resource cleanup remains unconfirmed.",
            flush=True,
        )
        print(
            f"Performance evidence retained in {output.relative_to(ROOT)}.", flush=True
        )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
