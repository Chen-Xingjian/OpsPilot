"""Explicit same-origin, CSRF-protected, bodyless answer requests."""

import re

from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from app.answers.service import AnswerService, AnswerUnavailable
from app.auth.config import AuthConfig
from app.auth.routes import SESSION_COOKIE, cookie_value, trusted_origin
from app.authz.routes import _error
from app.authz.service import AuthzError
from app.retrieval.service import RetrievalUnavailable


def build_router(config: AuthConfig, service: AnswerService) -> APIRouter:
    router = APIRouter(tags=["authorized-answers"])

    @router.post("/orders/{order_id}/answer")
    async def answer(order_id: str, request: Request) -> JSONResponse:
        if not trusted_origin(request, config, required=True):
            return _error(
                403, "FORBIDDEN", "This request requires the application origin."
            )
        token = cookie_value(request, SESSION_COOKIE)
        if token is None:
            return _error(401, "UNAUTHENTICATED", "A valid session is required.")
        csrf = request.headers.getlist("x-csrf-token")
        if len(csrf) != 1 or re.fullmatch(r"[a-f0-9]{64}", csrf[0]) is None:
            return _error(
                403, "FORBIDDEN", "This request requires session verification."
            )
        pairs = request.query_params.multi_items()
        if (
            len(request.scope.get("query_string", b"")) > 8192
            or len(dict(pairs)) != len(pairs)
            or set(dict(pairs)) - {"q", "include_draft"}
            or request.query_params.get("include_draft", "false")
            not in {"true", "false"}
        ):
            return _error(422, "INVALID_REQUEST", "The request parameters are invalid.")
        try:
            result = await service.answer(
                token,
                order_id,
                request.query_params.get("q", ""),
                include_draft=request.query_params.get("include_draft", "false")
                == "true",
                csrf=csrf[0],
            )
        except AuthzError as error:
            return _error(error.status_code, error.code, error.message)
        except (SQLAlchemyError, RetrievalUnavailable, AnswerUnavailable):
            return _error(
                503, "SERVICE_UNAVAILABLE", "The answer service is unavailable."
            )
        return JSONResponse(result.model_dump(mode="json"))

    return router
