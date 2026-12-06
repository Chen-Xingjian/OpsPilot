"""Same-origin bounded admission, cancellation and confirmed-action scheduling."""

import re
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from app.agent.contracts import AgentError
from app.agent.store import RunStore
from app.auth.config import AuthConfig
from app.auth.routes import SESSION_COOKIE, cookie_value, trusted_origin
from app.authz.routes import _error
from app.authz.service import AuthzError
from app.tickets.routes import build_router as ticket_router
from app.tickets.service import TicketService


def build_router(config: AuthConfig, service: RunStore) -> APIRouter:
    router = APIRouter(tags=["durable-workflows"])

    def invoke(
        request: Request,
        operation: Callable[[str, str], dict[str, Any]],
        allowed: frozenset[str],
    ) -> JSONResponse:
        if not trusted_origin(request, config, required=True):
            return _error(403, "FORBIDDEN", "The application origin is required.")
        token = cookie_value(request, SESSION_COOKIE)
        if token is None:
            return _error(401, "UNAUTHENTICATED", "A valid session is required.")
        csrf = request.headers.getlist("x-csrf-token")
        if len(csrf) != 1 or re.fullmatch(r"[a-f0-9]{64}", csrf[0]) is None:
            return _error(403, "FORBIDDEN", "Session verification is required.")
        pairs = request.query_params.multi_items()
        if (
            len(request.scope.get("query_string", b"")) > 8192
            or len(dict(pairs)) != len(pairs)
            or set(dict(pairs)) - allowed
        ):
            return _error(422, "INVALID_REQUEST", "The request parameters are invalid.")
        try:
            result = operation(token, csrf[0])
        except (AuthzError, AgentError) as error:
            return _error(error.status_code, error.code, error.message)
        except SQLAlchemyError:
            return _error(
                503, "SERVICE_UNAVAILABLE", "The workflow service is unavailable."
            )
        return JSONResponse(jsonable_encoder(result), status_code=202)

    @router.post("/agent/runs")
    def enqueue(request: Request) -> JSONResponse:
        return invoke(
            request,
            lambda token, csrf: service.enqueue(
                token,
                order_id=request.query_params.get("order_id", ""),
                query=request.query_params.get("q", ""),
                request_key=request.query_params.get("request_key", ""),
                csrf=csrf,
            ),
            frozenset({"order_id", "q", "request_key"}),
        )

    @router.post("/agent/runs/{run_id}/cancel")
    def cancel(run_id: str, request: Request) -> JSONResponse:
        return invoke(
            request,
            lambda token, csrf: service.cancel(token, run_id, csrf=csrf),
            frozenset(),
        )

    router.include_router(ticket_router(config, TicketService(service)))
    return router
