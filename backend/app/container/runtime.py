"""TLS API, bounded durable worker and dependency-aware container probes."""

import json
import math
import os
import signal
import ssl
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from app.agent.store import RunStore
from app.analytics.service import reader_is_safe
from app.auth.config import AuthConfig
from app.auth.provider import AuthFailure, Identity
from app.auth.store import SessionStore
from app.authz.service import AuthorizationService
from app.cloud.contracts import VerifiedDatabaseTarget
from app.config import Settings
from app.container.config import TLS_DIRECTORY, ContainerTarget, engine_for
from app.retrieval.config import CONFIG_SHA256, DEFAULT_INDEX_ID, SOURCE_MANIFEST_SHA256

HEARTBEAT = Path("/tmp/opspilot-worker-heartbeat.json")
MAX_HEARTBEAT_AGE = 20.0


def dependencies(
    target: VerifiedDatabaseTarget, app: Engine, reader: Engine | None = None
) -> None:
    with app.begin() as connection:
        target.verify(connection)
        if (
            connection.scalar(
                text(
                    "SELECT current_user=session_user "
                    "AND NOT (rolsuper OR rolcreatedb OR "
                    "rolcreaterole OR rolreplication OR rolbypassrls OR rolinherit) "
                    "AND NOT EXISTS(SELECT 1 FROM pg_auth_members "
                    "WHERE member=pg_roles.oid) "
                    "AND NOT has_schema_privilege(current_user,'public','CREATE') "
                    "AND NOT has_database_privilege("
                    "current_user,current_database(),'TEMP') "
                    "FROM pg_roles WHERE rolname=current_user"
                )
            )
            is not True
        ):
            raise ValueError("Runtime database role is unsafe")
        if (
            connection.scalar(
                text(
                    "SELECT count(*) FROM fixture_imports WHERE "
                    "manifest_sha256=:source "
                    "AND dataset_version='synthetic-commerce-v1'"
                ),
                {"source": SOURCE_MANIFEST_SHA256},
            )
            != 1
        ):
            raise ValueError("Frozen fixture import is not ready")
        if (
            connection.scalar(
                text(
                    "SELECT count(*) FROM policy_chunks c JOIN retrieval_indexes i "
                    "ON i.id=c.index_id WHERE i.id=:index AND i.config_sha256=:config "
                    "AND i.source_manifest_sha256=:source"
                ),
                {
                    "index": DEFAULT_INDEX_ID,
                    "config": CONFIG_SHA256,
                    "source": SOURCE_MANIFEST_SHA256,
                },
            )
            != 84
        ):
            raise ValueError("Frozen lexical retrieval index is not ready")
    if reader is not None:
        with reader.begin() as connection:
            target.verify(connection, schema=False)
            if not reader_is_safe(connection):
                raise ValueError("Restricted aggregate reader is not ready")


class UnavailableLocalProvider:
    """Local seeded sessions never authorize an external identity exchange."""

    def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        raise AuthFailure()

    def exchange(self, code: str, verifier: str, nonce_hash: str) -> Identity:
        raise AuthFailure()


def api(target: ContainerTarget) -> FastAPI:
    from app.main import create_app

    config = AuthConfig.from_environment()
    if (
        config is None
        or config.database_url != target.app_url.render_as_string(hide_password=False)
        or urlsplit(config.origin).hostname != "127.0.0.1"
    ):
        raise ValueError(
            "Container API requires explicit HTTPS local-origin authentication"
        )
    app_engine, reader = engine_for(target.app_url), engine_for(target.reader_url)
    application = create_app(
        Settings("production"),
        auth_config=config,
        auth_store=SessionStore(app_engine),
        auth_provider=UnavailableLocalProvider(),
        analytics_engine=reader,
        analytics_container_target=target,
    )

    @application.get("/api/ready", include_in_schema=False)
    def ready() -> JSONResponse:
        try:
            dependencies(target, app_engine, reader)
        except Exception:
            return JSONResponse({"status": "not_ready"}, status_code=503)
        return JSONResponse({"status": "ready"})

    # These engines are owned here, not by create_app's caller-provided store.
    original_lifespan = application.router.lifespan_context
    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            async with original_lifespan(app):
                yield
        finally:
            app_engine.dispose()
            reader.dispose()

    application.router.lifespan_context = lifespan
    return application


def probe_api() -> None:
    context = ssl.create_default_context(cafile=str(TLS_DIRECTORY / "tls.crt"))
    with urllib.request.urlopen(
        "https://127.0.0.1:8000/api/ready", context=context, timeout=12
    ) as response:
        if response.status != 200 or response.read(256) != b'{"status":"ready"}':
            raise ValueError("Container API is not ready")


def process_start(pid: int) -> str:
    if pid < 1:
        raise ValueError("Invalid worker process identity")
    # Linux kernel start ticks disambiguate PID reuse across a container restart.
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def heartbeat(*, ready: bool) -> None:
    body = {
        "pid": os.getpid(),
        "start": process_start(os.getpid()),
        "monotonic": time.monotonic(),
        "ready": ready,
    }
    with tempfile.NamedTemporaryFile(
        mode="w", dir=HEARTBEAT.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        json.dump(body, stream)
    try:
        os.replace(temporary, HEARTBEAT)
    finally:
        temporary.unlink(missing_ok=True)


def check_heartbeat(*, liveness: bool = False) -> None:
    if HEARTBEAT.is_symlink() or HEARTBEAT.stat().st_uid != os.getuid():
        raise ValueError("Invalid worker heartbeat file")
    with HEARTBEAT.open("rb") as stream:
        value = json.loads(stream.read(1025))
    if (
        not isinstance(value, dict)
        or set(value) != {"pid", "start", "monotonic", "ready"}
        or type(value["pid"]) is not int
        or type(value["monotonic"]) not in {float, int}
        or not math.isfinite(value["monotonic"])
        or not 0 <= time.monotonic() - value["monotonic"] <= MAX_HEARTBEAT_AGE
        or type(value["ready"]) is not bool
        or (not liveness and not value["ready"])
        or value["start"] != process_start(value["pid"])
    ):
        raise ValueError("Worker progress heartbeat is not current")
    os.kill(value["pid"], 0)


def probe_worker(target: ContainerTarget, *, liveness: bool = False) -> None:
    check_heartbeat(liveness=liveness)
    if not liveness:
        engine = engine_for(target.app_url)
        try:
            dependencies(target, engine)
        finally:
            engine.dispose()


def worker(target: ContainerTarget) -> None:
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    engine = engine_for(target.app_url)
    HEARTBEAT.unlink(missing_ok=True)
    store = RunStore(AuthorizationService(SessionStore(engine)))
    worker_id = "n20-worker-" + str(os.getpid())
    try:
        while not stopped.is_set():
            try:
                dependencies(target, engine)
                claim = store.claim(worker_id)
                heartbeat(ready=True)
                if claim is not None:
                    store.run_claim(claim, after_step=lambda _: heartbeat(ready=True))
                else:
                    stopped.wait(0.5)
            except SQLAlchemyError:
                # A dependency outage is unready; keep bounded polling alive so
                # readiness can recover without losing the durable database job.
                heartbeat(ready=False)
                stopped.wait(1)
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        engine.dispose()
