"""Exercise the real loopback API and Vite proxy after both dev scripts start."""

import hashlib
import json
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
OPENER = build_opener(ProxyHandler({}))


def request(
    port: int,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    method: str = "GET",
) -> tuple[int, dict[str, Any], str | None]:
    req = Request(
        f"http://127.0.0.1:{port}{path}",
        data=body,
        headers=headers or {},
        method=method,
    )
    try:
        response = OPENER.open(req, timeout=5)
    except HTTPError as error:
        response = error
    with response:
        return (
            response.status,
            json.load(response),
            response.headers.get("Cache-Control"),
        )


def main() -> None:
    path = "/api/orders/syn-order-000035"
    results = []
    expected = {
        "order_id": "syn-order-000035",
        "status": "pending",
        "region": "MY",
        "currency": "MYR",
        "amount": "1303.07",
        "created_at": "2026-09-14T01:35:16Z",
        "promised_at": "2026-09-18T17:53:37Z",
        "delivered_at": None,
        "cancelled_at": None,
    }
    digest = (
        "sha256:"
        + hashlib.sha256(
            (ROOT / "data/processed/n05/orders.jsonl").read_bytes()
        ).hexdigest()
    )
    for port in (8000, 5173):
        code, payload, cache = request(port, path)
        assert code == 200 and cache == "no-store"
        UUID(payload["request_id"])
        assert payload["order"] == expected
        assert payload["scope"] == "development-only" and payload["model"] == "fake"
        assert payload["synthetic"] is True
        evidence = payload["evidence"]
        assert len(evidence) == 1 and evidence[0]["facts"] == expected
        assert evidence[0]["source_sha256"] == digest
        assert payload["answer"]["evidence_ids"] == [evidence[0]["evidence_id"]]
        assert "1303.07" in payload["answer"]["text"]
        unavailable = []
        for order_id in ("syn-order-999999", "syn-order-000001", "syn-order-000002"):
            code, error, cache = request(port, "/api/orders/" + order_id)
            assert code == 404 and cache == "no-store"
            assert set(error) == {"code", "message", "request_id"}
            assert error["code"] == "ORDER_UNAVAILABLE"
            assert order_id not in json.dumps(error)
            UUID(error["request_id"])
            unavailable.append((error["code"], error["message"]))
        assert len(set(unavailable)) == 1
        results.append({"port": port, "authorized": "passed", "unavailable_cases": 3})
    for headers in ({"Host": "outside.invalid"}, {"Origin": "https://outside.invalid"}):
        code, error, cache = request(8000, path, headers=headers)
        assert code == 403 and cache == "no-store"
        assert error["code"] == "DEV_ACCESS_DENIED"
    code, payload, _ = request(
        8000,
        path,
        headers={
            "X-Forwarded-For": "198.51.100.10",
            "X-Actor-ID": "syn-actor-b-01",
            "X-Org-ID": "syn-org-b",
            "X-Request-ID": "client-must-not-select-request-id",
        },
    )
    assert code == 200 and payload["order"] == expected
    UUID(payload["request_id"])
    for route, body in (
        (path + "?org_id=syn-org-b", None),
        ("/api/orders/not-an-order", None),
        (path, b'{"actor_id":"syn-actor-b-01"}'),
    ):
        code, error, cache = request(8000, route, body=body)
        assert code == 400 and cache == "no-store"
        assert error["code"] == "INVALID_REQUEST"
    code, _, cache = request(8000, path, method="POST")
    assert code == 405 and cache == "no-store"
    print(
        json.dumps(
            {
                "status": "passed",
                "real_http_routes": results,
                "host_origin_rejections": 2,
                "invalid_requests_rejected": 3,
                "proxy_identity_headers_cannot_select_authority": True,
                "mutation_method_rejected": True,
                "claim": (
                    "Actual local processes only; "
                    "not human acceptance or production auth."
                ),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
