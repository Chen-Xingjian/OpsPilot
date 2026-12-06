"""ASGI entrypoint for the local OpsPilot skeleton."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from app.agent.routes import build_router as agent_router
from app.agent.store import RunStore
from app.analytics.routes import build_router as analytics_router
from app.analytics.service import AnalyticsService
from app.answers.fake import AnswerAdapter, FakeModel
from app.answers.generation import Generator
from app.answers.routes import build_router as answer_router
from app.answers.service import AnswerService
from app.api.health import router as health_router
from app.api.orders import build_router
from app.auth.config import AuthConfig
from app.auth.provider import CognitoProvider
from app.auth.routes import Provider, failure, install_log_filter
from app.auth.routes import build_router as auth_router
from app.auth.store import SessionStore
from app.authz.routes import build_router as authorization_router
from app.authz.service import AuthorizationService
from app.cloud.contracts import DatabaseTarget
from app.config import Settings
from app.observability import Telemetry
from app.observability.http import install as install_telemetry
from app.orders.fixtures import DEFAULT_DIRECTORY, load_snapshot


def create_app(
    settings: Settings | None = None,
    *,
    fixture_directory: Path = DEFAULT_DIRECTORY,
    adapter: AnswerAdapter | None = None,
    auth_config: AuthConfig | None = None,
    auth_store: SessionStore | None = None,
    auth_provider: Provider | None = None,
    auth_mode: Literal["cognito", "local_rehearsal"] = "cognito",
    answer_generator: Generator | None = None,
    analytics_engine: Engine | None = None,
    analytics_container_target: DatabaseTarget | None = None,
    telemetry: Telemetry | None = None,
) -> FastAPI:
    """Keep the demo disabled unless trusted startup configuration opts in."""
    configuration = settings if settings is not None else Settings.from_environment()
    if auth_mode not in {"cognito", "local_rehearsal"}:
        raise ValueError("Unknown authentication mode")
    if auth_mode == "local_rehearsal" and (
        configuration.environment != "development"
        or configuration.development_identity
        or auth_config is None
        or auth_store is None
        or auth_provider is None
        or urlsplit(auth_config.origin).hostname != "127.0.0.1"
        or make_url(auth_config.database_url).host != "127.0.0.1"
        or auth_store.engine.url != make_url(auth_config.database_url)
    ):
        raise ValueError("Local rehearsal requires explicit loopback-only dependencies")
    authentication = (
        auth_config if auth_config is not None else AuthConfig.from_environment()
    )
    if authentication is not None and configuration.development_identity:
        raise ValueError("Cognito and development identity cannot run together")
    owned_engine: Engine | None = None
    if authentication is not None:
        if auth_store is None:
            database_url = make_url(authentication.database_url)
            connect_args: dict[str, object] = {
                "connect_timeout": 5,
                "options": (
                    "-c statement_timeout=5000 -c lock_timeout=2000 "
                    "-c idle_in_transaction_session_timeout=10000"
                ),
            }
            if database_url.host in {"localhost", "127.0.0.1"}:
                connect_args["hostaddr"] = "127.0.0.1"
            owned_engine = create_engine(
                database_url,
                pool_pre_ping=True,
                hide_parameters=True,
                echo=False,
                pool_timeout=5,
                connect_args=connect_args,
            )
            auth_store = SessionStore(owned_engine)
        if auth_provider is None:
            auth_provider = CognitoProvider(authentication)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if owned_engine is not None:
                owned_engine.dispose()

    install_log_filter()
    application = FastAPI(
        title="OpsPilot API",
        version="0.1.0",
        description=(
            "Local development skeleton. Health reports process liveness only; "
            "The optional local synthetic order demo uses a fixed development "
            "identity and deterministic fake model. Optional Cognito authentication "
            "uses shared PostgreSQL sessions and scoped object reads. Live identity "
            "validation, cloud readiness and workflow execution require separate "
            "evidence."
        ),
        redoc_url=None,
        lifespan=lifespan,
    )
    application.include_router(health_router, prefix="/api")
    application.include_router(
        auth_router(authentication, auth_store, auth_provider, mode=auth_mode),
        prefix="/api",
    )
    if authentication is not None and auth_store is not None:
        application.include_router(
            authorization_router(authentication, AuthorizationService(auth_store)),
            prefix="/api",
        )

        application.include_router(
            agent_router(authentication, RunStore(AuthorizationService(auth_store))),
            prefix="/api",
        )

        application.include_router(
            answer_router(
                authentication,
                AnswerService(AuthorizationService(auth_store), answer_generator),
            ),
            prefix="/api",
        )

        application.include_router(
            analytics_router(
                authentication,
                AnalyticsService(
                    AuthorizationService(auth_store),
                    analytics_engine,
                    container_target=analytics_container_target,
                ),
            ),
            prefix="/api",
        )

    @application.middleware("http")
    async def protect_auth_responses(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        protected = (
            request.url.path.startswith("/api/auth/")
            or request.url.path == "/api/me"
            or (authentication is not None and request.url.path.startswith("/api/"))
        )
        if not protected:
            return await call_next(request)
        # These endpoints accept only bounded query/cookie/header credentials.
        # Reject at the first body chunk without buffering arbitrary payloads.
        response: Response
        async for chunk in request.stream():
            if chunk:
                response = failure(400)
                break
        else:
            response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Pragma": "no-cache",
                "Referrer-Policy": "no-referrer",
            }
        )
        return response

    if configuration.development_identity:
        snapshot = load_snapshot(fixture_directory)
        model = adapter if adapter is not None else FakeModel()
        application.include_router(build_router(snapshot, model), prefix="/api")

        @application.middleware("http")
        async def prevent_business_caching(
            request: Request, call_next: RequestResponseEndpoint
        ) -> Response:
            response = await call_next(request)
            if request.url.path.startswith("/api/orders"):
                response.headers["Cache-Control"] = "no-store"
            return response

    if telemetry is not None:
        install_telemetry(
            application,
            telemetry,
            authentication.origin if authentication is not None else telemetry.origin,
        )

    return application


app = create_app()
