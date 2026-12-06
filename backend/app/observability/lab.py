"""Explicit loopback-only fault rehearsal; never imported by production startup."""

import argparse
import asyncio
import html
import json
import os
import signal
import socket
import sys
import tempfile
import time
import uuid
from pathlib import Path
from types import FrameType
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from scripts.release_gate import source_snapshot
from sqlalchemy import create_engine
from starlette.responses import HTMLResponse, JSONResponse

from app.agent.runtime import work_once
from app.agent.store import RunStore
from app.answers.contracts import DraftPlan
from app.answers.generation import GenerationResult, GenerationTimeout
from app.auth.store import SessionStore
from app.auth.workbench_lab import build_lab, certificate
from app.authz.service import AuthorizationService
from app.db.fixtures import import_fixtures
from app.db.local import LocalDatabase, database
from app.db.migrate import ROOT, local_url, migrate
from app.observability import Telemetry
from app.observability.alerts import LocalAlertMonitor
from app.observability.cost import CostLedger
from app.retrieval.ingest import ingest


class RehearsalGenerator:
    """Exercise real deadline handling without a provider or fabricated token usage."""

    model_id = "local-rehearsal-v1"
    telemetry_rehearsal = True

    def __init__(self) -> None:
        self.timeout = True

    async def generate(self, context: dict[str, Any]) -> GenerationResult:
        if self.timeout:
            try:
                await asyncio.wait_for(asyncio.sleep(1), timeout=0.025)
            except TimeoutError:
                raise GenerationTimeout() from None
        plan = DraftPlan.model_validate(
            {
                "claim_order": context["required_claim_ids"],
                "style": "concise",
                "citation_ids": context["citation_ids"],
            }
        )
        return GenerationResult(plan, self.model_id, None, None)


def output_path(value: Path, *, fresh: bool) -> Path:
    result = value.absolute()
    if (
        result.parent != ROOT / "qa"
        or not result.name.startswith("n23-observability-")
        or any(p.is_symlink() for p in (result, *result.parents))
    ):
        raise ValueError("Use an immediate owned qa/n23-observability-* directory")
    if fresh:
        result.mkdir(mode=0o700)
    elif not result.is_dir():
        raise ValueError("The owned rehearsal output is missing")
    return result


def write_new(path: Path, value: object) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")


def worker_once(directory: Path, release_id: str, name: str) -> int:
    """Separate process over the parent's disposable database, no provider calls."""
    if not name.startswith("worker-") or Path(name).name != name:
        raise ValueError("Invalid local worker output")
    target = local_url(os.environ["OPSPILOT_DATABASE_URL"])
    engine = create_engine(
        target,
        hide_parameters=True,
        connect_args={"hostaddr": "127.0.0.1", "connect_timeout": 5},
    )
    telemetry = Telemetry(release_id, rehearsal=True)
    try:
        with telemetry.activate():
            processed = work_once(
                RunStore(AuthorizationService(SessionStore(engine))), "n23-lab-worker"
            )
        telemetry.drain()
        write_new(
            directory / name, {"processed": processed, "traces": telemetry.snapshot()}
        )
        return 0
    finally:
        telemetry.close()
        engine.dispose()


class Rehearsal:
    def __init__(self, origin: str, output: Path, database_url: str) -> None:
        self.origin = origin
        self.output = output
        self.database_url = local_url(database_url).render_as_string(
            hide_password=False
        )
        self.source = source_snapshot(ROOT)
        self.release_id = "sha256:" + self.source["tree_sha256"]
        self.alerts = LocalAlertMonitor()
        self.costs = CostLedger()
        self.worker_records: list[tuple[float, dict[str, Any]]] = []
        self.worker_records_expired = 0
        self.telemetry = Telemetry(
            self.release_id, origin=origin, observer=self.observe, rehearsal=True
        )
        self.generator = RehearsalGenerator()
        self.backend_recovered = False
        self.worker_lock = asyncio.Lock()
        self.worker_executions = 0

    def observe(self, record: dict[str, Any]) -> None:
        self.alerts.observe(record)
        self.costs.observe(record)

    def snapshot(self) -> dict[str, Any]:
        self.telemetry.drain()
        now = time.monotonic()
        retained = [
            (at, record) for at, record in self.worker_records if now - at < 900
        ]
        self.worker_records_expired += len(self.worker_records) - len(retained)
        self.worker_records = retained
        return {
            "schema_version": "opspilot-observability-rehearsal-v1",
            "rehearsal": True,
            "release_id": self.release_id,
            "traces": [*self.telemetry.snapshot(), *(r for _, r in retained)],
            "telemetry_health": self.telemetry.health(),
            "worker_records_expired": self.worker_records_expired,
            "alerts": self.alerts.snapshot(),
            "costs": self.costs.snapshot(),
            "external_model_calls": 0,
            "cloud_account_calls": 0,
            "external_alert_deliveries": 0,
            "worker_executions": self.worker_executions,
            "limits": [
                "Synthetic local faults and local alert receipts only",
                "Recent-request browser association is not proof of causality",
                "No real identity, CloudWatch delivery, model usage or billing proof",
            ],
        }

    async def worker(self) -> bool:
        async with self.worker_lock:
            if self.worker_executions >= 8:
                raise ValueError("The local worker rehearsal budget is exhausted")
            self.worker_executions += 1
            name = "worker-" + uuid.uuid4().hex + ".json"
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "app.observability.lab",
                "--output",
                str(self.output),
                "--worker-output",
                name,
                "--release-id",
                self.release_id,
                cwd=ROOT,
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "PYTHONPATH": f"{ROOT / 'backend'}:{ROOT}",
                    "OPSPILOT_DATABASE_URL": self.database_url,
                    "OPSPILOT_ENV": "development",
                    "LANGSMITH_TRACING": "false",
                    "LANGCHAIN_TRACING_V2": "false",
                    "AWS_EC2_METADATA_DISABLED": "true",
                },
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                code = await asyncio.wait_for(process.wait(), timeout=45)
            finally:
                if process.returncode is None:
                    process.kill()
                    await asyncio.wait_for(process.wait(), timeout=5)
            if code != 0:
                raise RuntimeError("Local worker rehearsal failed")
            path = self.output / name
            if path.is_symlink() or path.stat().st_size > 1024 * 1024:
                raise ValueError("Invalid bounded worker evidence")
            result = json.loads(path.read_bytes())
            records = result["traces"]
            if not isinstance(records, list) or len(records) > 512:
                raise ValueError("Invalid worker trace inventory")
            for record in records:
                self.observe(record)
            self.worker_records = [
                *self.worker_records,
                *((time.monotonic(), r) for r in records),
            ][-512:]
            return bool(result["processed"])


def install_rehearsal(application: FastAPI, state: Rehearsal) -> None:
    """Install diagnostics/fault routes only in this explicitly owned local CLI."""

    def allowed(request: Request) -> bool:
        return (
            request.headers.getlist("origin") == [state.origin]
            and not request.query_params
        )

    @application.get("/__lab/snapshot", include_in_schema=False)
    async def snapshot() -> JSONResponse:
        return JSONResponse(state.snapshot(), headers={"Cache-Control": "no-store"})

    @application.get("/__lab/observability", include_in_schema=False)
    async def dashboard() -> HTMLResponse:
        document = html.escape(json.dumps(state.snapshot(), indent=2))
        return HTMLResponse(
            "<!doctype html><html lang='en'><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>Local observability rehearsal</title>"
            "<h1>Local observability rehearsal</h1>"
            "<p>Synthetic faults and local receipts only. "
            "Refresh to inspect new records.</p>"
            "<p><a href='/auth'>Open account page</a></p><pre>"
            + document
            + "</pre></html>",
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": (
                    "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
                ),
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            },
        )

    @application.post("/api/__lab/backend-timeout", include_in_schema=False)
    async def backend_timeout(request: Request) -> JSONResponse:
        if not allowed(request):
            return JSONResponse({"error": "FORBIDDEN"}, status_code=403)
        if state.backend_recovered:
            return JSONResponse({"rehearsal": True, "status": "recovered"})
        try:
            await asyncio.wait_for(asyncio.sleep(1), timeout=0.025)
        except TimeoutError:
            return JSONResponse({"error": "REHEARSAL_TIMEOUT"}, status_code=504)
        raise AssertionError("The injected deadline did not expire")

    @application.post("/api/__lab/backend-recover", include_in_schema=False)
    async def backend_recover(request: Request) -> JSONResponse:
        if not allowed(request):
            return JSONResponse({"error": "FORBIDDEN"}, status_code=403)
        state.backend_recovered = True
        return JSONResponse(
            {"rehearsal": True, "next": "Verify the original operation"}
        )

    @application.post("/api/__lab/model-recover", include_in_schema=False)
    async def model_recover(request: Request) -> JSONResponse:
        if not allowed(request):
            return JSONResponse({"error": "FORBIDDEN"}, status_code=403)
        state.generator.timeout = False
        return JSONResponse(
            {"rehearsal": True, "next": "Verify an actual answer request"}
        )

    @application.post("/api/__lab/recover", include_in_schema=False)
    async def record_recovery(request: Request) -> JSONResponse:
        pairs = request.query_params.multi_items()
        if (
            request.headers.getlist("origin") != [state.origin]
            or len(pairs) != 2
            or set(dict(pairs)) != {"kind", "trace_id"}
            or request.query_params["kind"] not in {"http", "model"}
        ):
            return JSONResponse({"error": "FORBIDDEN"}, status_code=403)
        state.telemetry.drain()
        trace_id = request.query_params["trace_id"]
        kind = request.query_params["kind"]
        verified_request = next(
            (
                record["request_id"]
                for record in reversed(state.telemetry.snapshot())
                if record["trace_id"] == trace_id
                and record["kind"] == kind
                and record["status"] == "ok"
                and record["release_id"] == state.release_id
                and (
                    (kind == "model" and record["name"] == "model.generate")
                    or (
                        kind == "http"
                        and record["name"] == "http.request"
                        and record["attributes"].get("http.route")
                        == "/api/__lab/backend-timeout"
                    )
                )
            ),
            None,
        )
        verified = verified_request is not None and state.alerts.record_recovery(
            request.query_params["kind"],
            state.release_id,
            trace_id,
            verified_request_id=verified_request,
            rehearsal=True,
        )
        return JSONResponse({"rehearsal": True, "verified_recovery": verified})

    @application.post("/api/__lab/worker-once", include_in_schema=False)
    async def worker(request: Request) -> JSONResponse:
        if not allowed(request):
            return JSONResponse({"error": "FORBIDDEN"}, status_code=403)
        return JSONResponse({"rehearsal": True, "processed": await state.worker()})


class RehearsalServer(uvicorn.Server):
    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started:
            print("Local observability rehearsal ready.", flush=True)


def cleanup_confirmed(local: LocalDatabase | None, temporary: str | None) -> bool:
    """Verify the exact owned instance after interrupted context cleanup."""
    if local is None or temporary is None or Path(temporary).exists():
        return False
    try:
        return not local.docker.run(
            "container", "ls", "--all", "--filter", f"id={local.container}", "--quiet"
        )
    except Exception:
        return False


def interrupt(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--port", type=int, default=10043)
    parser.add_argument("--worker-output")
    parser.add_argument("--release-id", default="local-unversioned")
    args = parser.parse_args()
    if args.worker_output:
        return worker_once(
            output_path(args.output, fresh=False), args.release_id, args.worker_output
        )
    if not 1024 <= args.port <= 65535:
        parser.error("The local port must be between 1024 and 65535")
    output = output_path(args.output, fresh=True)
    previous = signal.signal(signal.SIGTERM, interrupt)
    state: Rehearsal | None = None
    clean = False
    local: LocalDatabase | None = None
    temporary: str | None = None
    try:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", args.port))
            listener.listen(128)
            with (
                tempfile.TemporaryDirectory(prefix="opspilot-n23-") as temporary,
                database() as local,
            ):
                migrate(local.url)
                engine = create_engine(local.url, hide_parameters=True)
                try:
                    with engine.begin() as connection:
                        import_fixtures(connection, ROOT / "data/processed/n05")
                        ingest(connection, ROOT / "data/processed/n05")
                    origin = f"https://127.0.0.1:{args.port}"
                    state = Rehearsal(origin, output, local.url)
                    application = build_lab(
                        engine,
                        origin,
                        "service",
                        1200,
                        telemetry=state.telemetry,
                        answer_generator=state.generator,
                    )
                    install_rehearsal(application, state)
                    cert, key = certificate(Path(temporary))
                    print(
                        "Starting observability rehearsal at "
                        f"{origin}/__lab/observability",
                        flush=True,
                    )
                    print(
                        "Synthetic local identity and model only. "
                        "Press Control+C to clean up.",
                        flush=True,
                    )
                    RehearsalServer(
                        uvicorn.Config(
                            application,
                            host="127.0.0.1",
                            port=args.port,
                            ssl_certfile=str(cert),
                            ssl_keyfile=str(key),
                            proxy_headers=False,
                            access_log=False,
                            log_level="error",
                            timeout_graceful_shutdown=10,
                        )
                    ).run(sockets=[listener])
                finally:
                    engine.dispose()
        clean = True
    except KeyboardInterrupt:
        clean = cleanup_confirmed(local, temporary)
    finally:
        signal.signal(signal.SIGTERM, previous)
        if state is not None:
            evidence = state.snapshot()
            evidence["owned_database_and_certificate_removed"] = clean
            evidence["source_unchanged"] = source_snapshot(ROOT) == state.source
            write_new(output / "summary.json", evidence)
            state.telemetry.close()
        print(
            "Owned observability database and certificate removed."
            if clean
            else "Rehearsal stopped; cleanup was not confirmed.",
            flush=True,
        )
    return 0 if clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
