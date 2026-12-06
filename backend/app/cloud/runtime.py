"""Production composition of existing services with explicit cloud dependencies."""

import signal
import ssl
import threading
import urllib.request
import uuid
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager, nullcontext

from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from app.agent.store import RunStore
from app.auth.provider import CognitoProvider
from app.auth.store import SessionStore
from app.authz.service import AuthorizationService
from app.cloud.config import TLS_DIRECTORY, CloudConfig, CloudTarget
from app.cloud.credentials import (
    CredentialsUnavailable,
    SecretCache,
    engine_for,
    secret_client,
)
from app.cloud.generation import CloudBedrockGenerator, CloudModelConfig
from app.config import Settings
from app.container.runtime import HEARTBEAT, check_heartbeat, dependencies, heartbeat
from app.observability import Telemetry


def api(config: CloudConfig, cache: SecretCache | None = None) -> FastAPI:
    if config.role != "api":
        raise ValueError("Cloud API requires its dedicated identity")
    from app.main import create_app

    activation = CloudModelConfig.from_environment()
    if activation.enabled and config.source_commit is None:
        raise ValueError("Cloud generation requires an exact source commit")
    generator = (
        CloudBedrockGenerator(config, activation) if activation.enabled else None
    )
    owned = ExitStack()
    try:
        telemetry = (
            Telemetry(config.release_id, origin=config.origin)
            if config.telemetry_enabled
            else None
        )
        if telemetry is not None:
            owned.callback(telemetry.close)
        credentials = (
            cache if cache is not None else SecretCache(config, secret_client())
        )
        target = CloudTarget(config)
        app_engine = engine_for(config, credentials)
        owned.callback(app_engine.dispose)
        reader = engine_for(config, credentials, reader=True)
        owned.callback(reader.dispose)
        authentication = config.auth_config()
        application = create_app(
            Settings("production"),
            auth_config=authentication,
            auth_store=SessionStore(app_engine),
            auth_provider=CognitoProvider(authentication),
            analytics_engine=reader,
            analytics_container_target=target,
            answer_generator=generator,
            telemetry=telemetry,
        )
        # Private process-local inspection only; no diagnostic HTTP route/exporter.
        application.state.cloud_telemetry = telemetry
        application.state.cloud_model_enabled = activation.enabled
    except BaseException:
        owned.close()
        raise

    @application.get("/api/ready", include_in_schema=False)
    def ready() -> JSONResponse:
        try:
            dependencies(target, app_engine, reader)
        except Exception:
            return JSONResponse({"status": "not_ready"}, status_code=503)
        return JSONResponse({"status": "ready"})

    original = application.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            async with original(app):
                yield
        finally:
            owned.close()

    application.router.lifespan_context = lifespan
    return application


def probe_api() -> None:
    context = ssl.create_default_context(cafile=str(TLS_DIRECTORY / "tls.crt"))
    with urllib.request.urlopen(
        "https://127.0.0.1:8000/api/ready", context=context, timeout=15
    ) as response:
        if response.status != 200 or response.read(256) != b'{"status":"ready"}':
            raise ValueError("Cloud API dependencies are not ready")


def probe_worker(config: CloudConfig, *, liveness: bool = False) -> None:
    if config.role != "worker":
        raise ValueError("Cloud worker requires its dedicated identity")
    if CloudModelConfig.from_environment().enabled:
        raise ValueError("Cloud worker cannot enable model invocation")
    check_heartbeat(liveness=liveness)
    if liveness:
        return
    cache = SecretCache(config, secret_client())
    engine = engine_for(config, cache)
    try:
        dependencies(CloudTarget(config), engine)
    finally:
        engine.dispose()


def run_worker(config: CloudConfig) -> None:
    if config.role != "worker":
        raise ValueError("Cloud worker requires its dedicated identity")
    if CloudModelConfig.from_environment().enabled:
        raise ValueError("Cloud worker cannot enable model invocation")
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    with ExitStack() as owned:
        telemetry = Telemetry(config.release_id) if config.telemetry_enabled else None
        if telemetry is not None:
            owned.callback(telemetry.close)
        cache = SecretCache(config, secret_client())
        engine = engine_for(config, cache)
        owned.callback(engine.dispose)
        target = CloudTarget(config)
        store = RunStore(AuthorizationService(SessionStore(engine)))
        HEARTBEAT.unlink(missing_ok=True)
        worker_id = "cloud-worker-" + uuid.uuid4().hex
        try:
            while not stopped.is_set():
                try:
                    dependencies(target, engine)
                    claim = store.claim(worker_id)
                    heartbeat(ready=True)
                    if claim is not None:
                        with telemetry.activate() if telemetry else nullcontext():
                            store.run_claim(
                                claim, after_step=lambda _: heartbeat(ready=True)
                            )
                    else:
                        stopped.wait(0.5)
                except (SQLAlchemyError, CredentialsUnavailable, ValueError):
                    heartbeat(ready=False)
                    stopped.wait(1)
        finally:
            HEARTBEAT.unlink(missing_ok=True)
