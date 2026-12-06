"""Authenticated-page-independent diagnostics remain bodyless and same-origin."""

import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.observability import Telemetry

ORIGIN = "https://127.0.0.1:8443"


def test_default_application_emits_no_diagnostic_headers_even_with_export_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://unapproved.invalid")
    with TestClient(create_app(Settings())) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    assert not any(name.startswith("x-opspilot-") for name in response.headers)


def test_request_receipt_correlates_browser_error_without_private_data() -> None:
    telemetry = Telemetry(origin=ORIGIN, rehearsal=True)
    try:
        with TestClient(
            create_app(Settings(), telemetry=telemetry), base_url=ORIGIN
        ) as client:
            response = client.get(
                "/api/health?private=PRIVATE_CANARY",
                headers={
                    "authorization": "Bearer PRIVATE_CANARY",
                    "x-opspilot-request-id": "f" * 32,
                    "traceparent": "PRIVATE_CANARY",
                },
            )
            request_id, trace_id, receipt = (
                response.headers[k]
                for k in (
                    "x-opspilot-request-id",
                    "x-opspilot-trace-id",
                    "x-opspilot-telemetry-receipt",
                )
            )
            assert request_id != "f" * 32
            sent = client.post(
                "/api/telemetry/browser",
                params={"event": "browser_exception", "receipt": receipt},
                headers={"origin": ORIGIN},
            )
            assert sent.status_code == 202
            assert "x-opspilot-telemetry-receipt" not in sent.headers
            again = client.post(
                "/api/telemetry/browser",
                params={"event": "browser_exception", "receipt": receipt},
                headers={"origin": ORIGIN},
            )
            assert again.status_code == 400
        records = telemetry.snapshot()
        assert len(records) == 2
        browser = records[1]
        assert (
            browser["kind"] == "browser"
            and browser["error_code"] == "browser_exception"
        )
        assert browser["request_id"] == request_id and browser["trace_id"] != trace_id
        assert browser["parent_span_id"] is None
        assert browser["attributes"]["linked_trace_id"] == trace_id
        assert browser["attributes"]["association"] == "recent_request"
        assert "PRIVATE_CANARY" not in json.dumps(
            records
        ) and receipt not in json.dumps(records)
    finally:
        telemetry.close()


@pytest.mark.parametrize(
    "variant", ["origin", "body", "duplicate", "extra", "unknown", "forged", "oversize"]
)
def test_browser_intake_rejects_untrusted_fields(variant: str) -> None:
    telemetry = Telemetry(origin=ORIGIN)
    try:
        with TestClient(
            create_app(Settings(), telemetry=telemetry), base_url=ORIGIN
        ) as client:
            receipt = client.get("/api/health").headers["x-opspilot-telemetry-receipt"]
            query = f"event=browser_exception&receipt={receipt}"
            headers = {
                "origin": "https://unapproved.invalid"
                if variant == "origin"
                else ORIGIN
            }
            if variant == "duplicate":
                query += "&event=browser_exception"
            if variant == "extra":
                query += "&message=PRIVATE_CANARY"
            if variant == "unknown":
                query = query.replace("browser_exception", "PRIVATE_CANARY")
            if variant == "oversize":
                query += "&x=" + "a" * 10000
            if variant == "forged":
                query = query.replace(receipt, "f" * 64)
            response = client.post(
                "/api/telemetry/browser?" + query,
                headers=headers,
                content=b"PRIVATE_CANARY" if variant == "body" else b"",
            )
            assert response.status_code == 400
        assert len(telemetry.snapshot()) == 1
        assert "PRIVATE_CANARY" not in json.dumps(telemetry.snapshot())
    finally:
        telemetry.close()


def test_receipt_storage_failure_does_not_change_business_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    telemetry = Telemetry(origin=ORIGIN)

    def failure(_: object) -> str:
        raise OSError("PRIVATE_CANARY")

    monkeypatch.setattr(telemetry, "issue_receipt", failure)
    try:
        with TestClient(
            create_app(Settings(), telemetry=telemetry), base_url=ORIGIN
        ) as client:
            response = client.get("/api/health")
        assert response.status_code == 200
        assert telemetry.health()["export_failures"] == 1
        assert "PRIVATE_CANARY" not in response.text
    finally:
        telemetry.close()
