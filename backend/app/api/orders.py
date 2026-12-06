"""Local transport checks precede scoped lookup and the fake adapter call."""

import ipaddress
import re
from uuid import uuid4

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse

from app.answers.fake import AnswerAdapter, validated_answer
from app.orders.contracts import OrderEvidence, OrderResponse
from app.orders.fixtures import FixtureSnapshot

LOCAL_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::(?:5173|8000))?")
LOCAL_ORIGINS = {
    f"http://{host}:{port}"
    for host in ("localhost", "127.0.0.1", "[::1]")
    for port in (5173, 8000)
}
ERRORS = {
    400: ("INVALID_REQUEST", "The order request is invalid."),
    403: ("DEV_ACCESS_DENIED", "The local development request is not permitted."),
    404: ("ORDER_UNAVAILABLE", "The order is not available."),
    503: ("ANSWER_UNAVAILABLE", "An evidence-based answer is currently unavailable."),
}


def local_request(request: Request) -> bool:
    if request.client is None:
        return False
    try:
        if not ipaddress.ip_address(request.client.host).is_loopback:
            return False
    except ValueError:
        return False
    hosts = request.headers.getlist("host")
    if len(hosts) != 1 or LOCAL_HOST.fullmatch(hosts[0]) is None:
        return False
    origins = request.headers.getlist("origin")
    return not origins or (len(origins) == 1 and origins[0] in LOCAL_ORIGINS)


def error_response(status: int, request_id: str) -> JSONResponse:
    code, message = ERRORS[status]
    return JSONResponse(
        status_code=status,
        content={"code": code, "message": message, "request_id": request_id},
        headers={"Cache-Control": "no-store"},
    )


def build_router(snapshot: FixtureSnapshot, adapter: AnswerAdapter) -> APIRouter:
    router = APIRouter(tags=["local-development"])

    @router.get(
        "/orders/{order_id:path}",
        response_model=OrderResponse,
        summary="Read an owned synthetic order with a fake-model fact answer",
        description=(
            "Explicit local-development mode only. No production authentication, "
            "policy retrieval, live model, database or action is implemented."
        ),
    )
    async def read_order(
        order_id: str, request: Request
    ) -> OrderResponse | JSONResponse:
        request_id = str(uuid4())
        if not local_request(request):
            return error_response(403, request_id)
        if (
            request.query_params
            or re.fullmatch(r"syn-order-[0-9]{6}", order_id) is None
        ):
            return error_response(400, request_id)
        # GET has no body contract. Stop at the first chunk, without buffering
        # an arbitrarily large unsupported request body.
        async for chunk in request.stream():
            if chunk:
                return error_response(400, request_id)
        facts = snapshot.owned_order(order_id)
        if facts is None:
            return error_response(404, request_id)
        evidence = OrderEvidence(
            evidence_id=f"order:{facts.order_id}",
            record_id=facts.order_id,
            source_sha256=snapshot.orders_sha256,
            facts=facts,
        )
        try:
            answer = validated_answer(adapter, evidence)
        except Exception:
            # Adapter exceptions/output can contain data; never echo or log them.
            return error_response(503, request_id)
        return OrderResponse(
            request_id=request_id,
            order=facts,
            evidence=(evidence,),
            answer=answer,
        )

    return router
