"""Same-origin exact preview and explicit confirmation endpoints."""

import re
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from app.answers.service import AnswerUnavailable
from app.auth.config import AuthConfig
from app.auth.routes import SESSION_COOKIE, cookie_value, trusted_origin
from app.authz.routes import _error
from app.authz.service import AuthzError
from app.retrieval.service import RetrievalUnavailable
from app.tickets.contracts import TicketError
from app.tickets.service import TicketService


def build_router(config: AuthConfig, service: TicketService) -> APIRouter:
    router = APIRouter(tags=["confirmed-simulation"])

    def invoke(
        request: Request,
        operation: Callable[[str, str], dict[str, Any]],
        *,
        allowed: frozenset[str] = frozenset(),
        write: bool = True,
    ) -> JSONResponse:
        if write and not trusted_origin(request, config, required=True):
            return _error(403, "FORBIDDEN", "The application origin is required.")
        token = cookie_value(request, SESSION_COOKIE)
        if token is None:
            return _error(401, "UNAUTHENTICATED", "A valid session is required.")
        csrf = request.headers.getlist("x-csrf-token")
        if write and (len(csrf) != 1 or re.fullmatch(r"[a-f0-9]{64}", csrf[0]) is None):
            return _error(403, "FORBIDDEN", "Session verification is required.")
        pairs = request.query_params.multi_items()
        if (
            len(request.scope.get("query_string", b"")) > 8192
            or len(dict(pairs)) != len(pairs)
            or set(dict(pairs)) - allowed
        ):
            return _error(422, "INVALID_REQUEST", "The request parameters are invalid.")
        try:
            result = operation(token, csrf[0] if write else "")
        except (AuthzError, TicketError) as error:
            return _error(error.status_code, error.code, error.message)
        except (SQLAlchemyError, AnswerUnavailable, RetrievalUnavailable):
            return _error(
                503, "SERVICE_UNAVAILABLE", "The workflow service is unavailable."
            )
        return JSONResponse(
            jsonable_encoder(result),
            status_code=202 if result["status"] == "queued" and write else 200,
        )

    @router.post("/agent/runs/{run_id}/draft")
    def draft(run_id: str, request: Request) -> JSONResponse:
        return invoke(
            request,
            lambda token, csrf: service.draft(
                token,
                run_id,
                category=request.query_params.get("category", ""),
                summary=request.query_params.get("summary", ""),
                csrf=csrf,
            ),
            allowed=frozenset({"category", "summary"}),
        )

    @router.post("/agent/runs/{run_id}/confirm")
    def confirm(run_id: str, request: Request) -> JSONResponse:
        def operation(token: str, csrf: str) -> dict[str, Any]:
            credentials = request.headers.getlist("x-confirmation-token")
            keys = request.headers.getlist("x-idempotency-key")
            if len(credentials) != 1 or len(keys) != 1:
                raise TicketError(422, "INVALID_REQUEST")
            return service.confirm(
                token,
                run_id,
                draft_id=request.query_params.get("draft_id", ""),
                payload_hash=request.query_params.get("payload_hash", ""),
                credential=credentials[0],
                idempotency_key=keys[0],
                csrf=csrf,
            )

        return invoke(
            request, operation, allowed=frozenset({"draft_id", "payload_hash"})
        )

    @router.get("/agent/runs/{run_id}/action")
    def action(run_id: str, request: Request) -> JSONResponse:
        return invoke(
            request, lambda token, _: service.action(token, run_id), write=False
        )

    return router
