"""HTTPS-only BFF routes with opaque cookies and shared, revocable sessions."""

import logging
import re
import secrets
from datetime import UTC, datetime
from typing import Literal, Protocol
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse, RedirectResponse, Response

from app.auth.config import AuthConfig
from app.auth.provider import AuthFailure, Identity
from app.auth.store import SessionStore, digest

SESSION_COOKIE = "__Host-opspilot-session"
LOGIN_COOKIE = "__Host-opspilot-login"


class Provider(Protocol):
    def authorization_url(self, state: str, nonce: str, verifier: str) -> str: ...

    def exchange(self, code: str, verifier: str, nonce_hash: str) -> Identity: ...


class RedactAccessQuery(logging.Filter):
    """Uvicorn's request-target argument must never retain callback codes."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) == 5:
            values = list(record.args)
            if isinstance(values[2], str):
                values[2] = values[2].split("?", 1)[0]
            record.args = tuple(values)
        return True


def install_log_filter() -> None:
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, RedactAccessQuery) for item in logger.filters):
        logger.addFilter(RedactAccessQuery())


def failure(status: int, code: str = "authentication_failed") -> JSONResponse:
    return JSONResponse(
        {
            "code": code,
            "message": "Authentication request could not be completed.",
            "request_id": secrets.token_hex(8),
        },
        status_code=status,
    )


def cookie_value(request: Request, name: str) -> str | None:
    values = [
        part.strip().partition("=")[2]
        for header in request.headers.getlist("cookie")
        for part in header.split(";")
        if part.strip().partition("=")[0] == name
    ]
    if len(values) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{43}", values[0]):
        return None
    return values[0]


def trusted_origin(
    request: Request, config: AuthConfig, *, required: bool = False
) -> bool:
    origins = request.headers.getlist("origin")
    return (
        request.url.scheme == "https"
        and request.headers.getlist("host") == [urlsplit(config.origin).netloc]
        and (origins == [config.origin] or (not required and not origins))
    )


def _set_cookie(response: Response, name: str, value: str, age: int) -> None:
    response.set_cookie(
        name, value, max_age=age, secure=True, httponly=True, samesite="lax", path="/"
    )


def _clear_cookie(response: Response, name: str) -> None:
    response.delete_cookie(name, secure=True, httponly=True, samesite="lax", path="/")


def build_router(
    config: AuthConfig | None,
    store: SessionStore | None,
    provider: Provider | None,
    *,
    mode: Literal["cognito", "local_rehearsal"] = "cognito",
) -> APIRouter:
    router = APIRouter(include_in_schema=config is not None)

    @router.get("/auth/status")
    def status() -> dict[str, str]:
        return {"mode": mode if config is not None else "unconfigured"}

    @router.get("/auth/login")
    def login(request: Request) -> Response:
        if config is None or store is None or provider is None:
            return failure(503, "authentication_unavailable")
        if not trusted_origin(request, config) or request.url.query:
            return failure(400)
        state, binding, nonce = (secrets.token_urlsafe(32) for _ in range(3))
        verifier = secrets.token_urlsafe(48)
        try:
            destination = provider.authorization_url(state, nonce, verifier)
            store.begin_login(state, binding, nonce, verifier)
        except (SQLAlchemyError, AuthFailure):
            return failure(503, "authentication_unavailable")
        response = RedirectResponse(destination, status_code=303)
        _set_cookie(response, LOGIN_COOKIE, binding, 300)
        return response

    @router.get("/auth/callback")
    def callback(request: Request) -> Response:
        def reject(status_code: int) -> Response:
            response = failure(status_code)
            _clear_cookie(response, LOGIN_COOKIE)
            return response

        if config is None or store is None or provider is None:
            return reject(503)
        if not trusted_origin(request, config) or len(request.url.query) > 8192:
            return reject(400)
        pairs = request.query_params.multi_items()
        params = dict(pairs)
        keys = set(params)
        if len(pairs) != len(params) or not (
            keys == {"code", "state"}
            or {"error", "state"} <= keys <= {"error", "state", "error_description"}
        ):
            return reject(400)
        state, binding = params["state"], cookie_value(request, LOGIN_COOKIE)
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", state) or binding is None:
            return reject(400)
        code = params.get("code")
        if code is not None and not re.fullmatch(r"[\x21-\x7e]{1,4096}", code):
            return reject(400)
        try:
            pending = store.consume_login(state, binding)
            if pending is None or code is None:
                return reject(400)
            identity = provider.exchange(code, pending.verifier, pending.nonce_hash)
            token = secrets.token_urlsafe(32)
            session = store.create_session(
                identity.subject,
                token,
                digest("csrf:" + token),
                identity.expires_at,
                config.session_seconds,
                previous_token=cookie_value(request, SESSION_COOKIE),
            )
            if session is None:
                return reject(403)
        except AuthFailure:
            return reject(400)
        except SQLAlchemyError:
            return reject(503)
        response = RedirectResponse("/auth", status_code=303)
        age = max(
            0,
            min(
                config.session_seconds,
                int((session.expires_at - datetime.now(UTC)).total_seconds()),
            ),
        )
        _set_cookie(response, SESSION_COOKIE, token, age)
        _clear_cookie(response, LOGIN_COOKIE)
        return response

    @router.get("/me")
    def me(request: Request) -> Response:
        if config is None or store is None:
            return failure(503, "authentication_unavailable")
        if not trusted_origin(request, config) or request.url.query:
            return failure(400)
        token = cookie_value(request, SESSION_COOKIE)
        if token is None:
            return failure(401)
        try:
            session = store.lookup(token)
        except SQLAlchemyError:
            return failure(503, "authentication_unavailable")
        if session is None:
            return failure(401)
        return JSONResponse(
            {
                "user_id": session.user_id,
                "org_id": session.org_id,
                "role": session.role,
                "csrf_token": digest("csrf:" + token),
            }
        )

    @router.post("/auth/logout")
    def logout(request: Request) -> Response:
        if config is None or store is None:
            return failure(503, "authentication_unavailable")
        headers = request.headers.getlist("x-csrf-token")
        if (
            not trusted_origin(request, config, required=True)
            or request.url.query
            or len(headers) != 1
            or not re.fullmatch(r"[a-f0-9]{64}", headers[0])
        ):
            return failure(403)
        token = cookie_value(request, SESSION_COOKIE)
        if token is None:
            return failure(401)
        try:
            revoked = store.revoke(token, headers[0])
        except SQLAlchemyError:
            return failure(503, "authentication_unavailable")
        if not revoked:
            return failure(403)
        destination = (
            config.origin + "/auth"
            if mode == "local_rehearsal"
            else config.domain
            + "/logout?"
            + urlencode(
                {
                    "client_id": config.client_id,
                    "logout_uri": config.origin + "/auth",
                }
            )
        )
        response = JSONResponse({"logout_url": destination})
        _clear_cookie(response, SESSION_COOKIE)
        _clear_cookie(response, LOGIN_COOKIE)
        return response

    return router
