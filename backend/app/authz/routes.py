"""Authenticated object reads; identity fields never come from request data."""

import re
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from app.auth.config import AuthConfig
from app.auth.routes import SESSION_COOKIE, cookie_value, trusted_origin
from app.authz.service import AuthorizationService, AuthzError
from app.retrieval.service import RetrievalService, RetrievalUnavailable


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"code": code, "message": message, "request_id": secrets.token_hex(8)},
        status_code=status,
    )


def build_router(config: AuthConfig, service: AuthorizationService) -> APIRouter:
    router = APIRouter(tags=["authorized-objects"])

    def invoke(
        request: Request,
        operation: Callable[[str], Any],
        query_keys: frozenset[str] = frozenset(),
    ) -> JSONResponse:
        if not trusted_origin(request, config):
            return _error(400, "INVALID_REQUEST", "The request parameters are invalid.")
        token = cookie_value(request, SESSION_COOKIE)
        if token is None:
            return _error(401, "UNAUTHENTICATED", "A valid session is required.")
        if len(request.scope.get("query_string", b"")) > 8192:
            return _error(422, "INVALID_REQUEST", "The request parameters are invalid.")
        pairs = request.query_params.multi_items()
        if len(dict(pairs)) != len(pairs) or not set(dict(pairs)) <= query_keys:
            return _error(422, "INVALID_REQUEST", "The request parameters are invalid.")
        try:
            result = operation(token)
        except AuthzError as error:
            return _error(error.status_code, error.code, error.message)
        except (SQLAlchemyError, RetrievalUnavailable):
            return _error(503, "SERVICE_UNAVAILABLE", "The service is unavailable.")
        # Preserve decimal money as a decimal string, not a binary float.
        return JSONResponse(jsonable_encoder(result, custom_encoder={Decimal: str}))

    def region(request: Request) -> str:
        value = request.query_params.get("region", "")
        if value not in {"SG", "MY"}:
            raise AuthzError(422, "INVALID_REQUEST")
        return value

    @router.get("/retrieval/policies")
    def retrieve(request: Request) -> JSONResponse:
        def read(token: str) -> dict[str, Any]:
            limit = request.query_params.get("limit", "5")
            if not re.fullmatch(r"[1-9]|10", limit):
                raise AuthzError(422, "INVALID_REQUEST")
            return {
                "passages": RetrievalService(service).search(
                    token,
                    request.query_params.get("q", ""),
                    region(request),
                    limit=int(limit),
                ),
                "mode": "local_lexical_vector_baseline",
                "generation_status": "not_run",
            }

        return invoke(request, read, frozenset({"q", "region", "limit"}))

    @router.get("/orders/{order_id}")
    def order(order_id: str, request: Request) -> JSONResponse:
        return invoke(request, lambda token: service.order(token, order_id))

    @router.get("/orders/{order_id}/evidence")
    def order_evidence(order_id: str, request: Request) -> JSONResponse:
        def read(token: str) -> dict[str, Any]:
            limit = request.query_params.get("limit", "5")
            if not re.fullmatch(r"[1-9]|10", limit):
                raise AuthzError(422, "INVALID_REQUEST")
            return RetrievalService(service).order_evidence(
                token,
                order_id,
                request.query_params.get("q", ""),
                limit=int(limit),
            )

        return invoke(request, read, frozenset({"q", "limit"}))

    @router.get("/policies")
    def policies(request: Request) -> JSONResponse:
        return invoke(
            request,
            lambda token: {
                "policies": service.policies(token, region(request), datetime.now(UTC))
            },
            frozenset({"region"}),
        )

    @router.get("/policies/{document_id}/{version}")
    def policy(document_id: str, version: str, request: Request) -> JSONResponse:
        def read(token: str) -> dict[str, Any]:
            if not re.fullmatch(r"[1-9][0-9]{0,9}", version):
                raise AuthzError(422, "INVALID_REQUEST")
            return service.policy(
                token, document_id, int(version), region(request), datetime.now(UTC)
            )

        return invoke(request, read, frozenset({"region"}))

    @router.get("/tickets/{ticket_id}")
    def ticket(ticket_id: str, request: Request) -> JSONResponse:
        return invoke(request, lambda token: service.ticket(token, ticket_id))

    @router.get("/agent/runs/{run_id}")
    def run(run_id: str, request: Request) -> JSONResponse:
        return invoke(request, lambda token: service.run(token, run_id))

    @router.get("/agent/runs/{run_id}/events")
    def events(run_id: str, request: Request) -> JSONResponse:
        def read(token: str) -> dict[str, Any]:
            cursor = request.query_params.get("after", "0")
            if not re.fullmatch(r"0|[1-9][0-9]{0,18}", cursor):
                raise AuthzError(422, "INVALID_REQUEST")
            return {"events": service.events(token, run_id, int(cursor))}

        return invoke(request, read, frozenset({"after"}))

    # Private checkpoint state and effect execution have no HTTP route here.
    return router
