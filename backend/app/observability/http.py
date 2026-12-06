"""Bodyless same-origin browser diagnostics and safe server request correlation."""

import secrets

from fastapi import FastAPI, Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse, Response

from app.observability.core import ENUMS, ROUTES, Telemetry

INTAKE = "/api/telemetry/browser"
EVENTS = {
    "browser_exception": "browser.exception",
    "unhandled_rejection": "browser.unhandled_rejection",
    "render_exception": "browser.render_exception",
    "network_failure": "browser.network_failure",
}


def install(application: FastAPI, telemetry: Telemetry, origin: str | None) -> None:
    """No raw body, URL, exception, header or identity enters a telemetry field."""

    async def capture(request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path == INTAKE:
            return await call_next(request)
        with telemetry.span(
            "http", "http.request", request_id=secrets.token_hex(16)
        ) as event:
            method = (
                request.method if request.method in ENUMS["http.method"] else "OTHER"
            )
            event.attribute("http.method", method)
            response = await call_next(request)
            try:
                route = getattr(request.scope.get("route"), "path", "unmatched")
                event.attribute("http.route", route if route in ROUTES else "unmatched")
                event.attribute("http.status_code", response.status_code)
                if response.status_code >= 500:
                    event.outcome(
                        "error",
                        "backend_timeout"
                        if response.status_code == 504
                        else "backend_error",
                    )
                elif response.status_code >= 400:
                    event.outcome("unavailable", "request_rejected")
                if event.request_id and event.trace_id:
                    response.headers["x-opspilot-request-id"] = event.request_id
                    response.headers["x-opspilot-trace-id"] = event.trace_id
                    response.headers["x-opspilot-release-id"] = telemetry.release_id
                    if event.run_id:
                        response.headers["x-opspilot-run-id"] = event.run_id
                    receipt = (
                        telemetry.issue_receipt(event) if origin is not None else None
                    )
                    if receipt:
                        response.headers["x-opspilot-telemetry-receipt"] = receipt
            except Exception:
                telemetry.export_failures += 1
            return response

    application.add_middleware(BaseHTTPMiddleware, dispatch=capture)

    @application.post(INTAKE, include_in_schema=False)
    async def browser(request: Request) -> JSONResponse:
        def refused() -> JSONResponse:
            return JSONResponse(
                {
                    "error": {
                        "code": "INVALID_REQUEST",
                        "message": "Diagnostic request rejected.",
                    }
                },
                status_code=400,
                headers={"Cache-Control": "no-store"},
            )

        origins = request.headers.getlist("origin")
        if origin is None or origins != [origin]:
            return refused()
        async for chunk in request.stream():
            if chunk:
                return refused()
        if len(request.scope.get("query_string", b"")) > 256:
            return refused()
        pairs = request.query_params.multi_items()
        values = dict(pairs)
        if (
            len(pairs) != 2
            or set(values) != {"event", "receipt"}
            or values["event"] not in EVENTS
        ):
            return refused()
        receipt = telemetry.consume_receipt(values["receipt"])
        if receipt is None:
            return refused()
        with telemetry.span(
            "browser",
            EVENTS[values["event"]],
            request_id=receipt.request_id,
            run_id=receipt.run_id,
            linked=receipt,
            attributes={
                "association": "recent_request",
                "linked_trace_id": receipt.trace_id,
                "linked_span_id": receipt.span_id,
            },
        ) as event:
            event.outcome("error", values["event"])
        return JSONResponse(
            {"accepted": True}, status_code=202, headers={"Cache-Control": "no-store"}
        )
