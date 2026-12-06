"""Real SDK, context and sink behavior with hostile metadata and failures."""

import asyncio
import json
import threading
import time
from typing import Any

import pytest
from opentelemetry import trace

from app.observability import Telemetry, span
from app.observability.core import attach_run


def test_actual_sdk_parent_context_and_safe_attributes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    monkeypatch.setenv("OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED", "true")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "secret=private-canary")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://private-canary.invalid")
    provider = trace.get_tracer_provider()
    telemetry = Telemetry(rehearsal=True)
    try:
        with (
            telemetry.span("http", "http.request", request_id="a" * 32) as parent,
            span(
                "model",
                "model.generate",
                attributes={
                    "prompt_version": "supported-claims-v1",
                    "private": "private-canary",
                },
            ) as child,
        ):
            child.attribute("input_tokens", 12)
            child.attribute("output_tokens", 7)
            child.attribute("model_version", "private-canary")
            child.attribute("rehearsal", True)
            child.outcome("error", "model_timeout")
            assert child.trace_id == parent.trace_id
        model, request = telemetry.snapshot()
        assert model["parent_span_id"] == request["span_id"]
        assert model["request_id"] == "a" * 32
        assert model["attributes"] == {
            "rehearsal": True,
            "prompt_version": "supported-claims-v1",
            "input_tokens": 12,
            "output_tokens": 7,
        }
        assert model["status"] == "error" and model["error_code"] == "model_timeout"
        assert model["duration_ms"] >= 0
        assert "private-canary" not in json.dumps(telemetry.snapshot())
        assert trace.get_tracer_provider() is provider
        assert dict(telemetry._provider.resource.attributes) == {
            "service.name": "opspilot",
            "service.version": "local-unversioned",
        }
    finally:
        telemetry.close()


def test_exception_message_stack_and_cancellation_never_exported() -> None:
    telemetry = Telemetry()
    try:
        with pytest.raises(RuntimeError), telemetry.span("tool", "tool.execute"):
            raise RuntimeError("secret-token-and-private-query")
        with (
            pytest.raises(asyncio.CancelledError),
            telemetry.span("model", "model.generate"),
        ):
            raise asyncio.CancelledError("private-cancellation")
        records = telemetry.snapshot()
        assert [r["status"] for r in records] == ["error", "cancelled"]
        assert "secret" not in json.dumps(records) and "private" not in json.dumps(
            records
        )
    finally:
        telemetry.close()


def test_active_context_isolated_for_concurrent_coroutines() -> None:
    telemetry = Telemetry()

    async def operation(request_id: str) -> None:
        with telemetry.span("http", "http.request", request_id=request_id):
            await asyncio.sleep(0)
            with span("agent", "agent.enqueue"):
                attach_run("run-" + request_id)

    async def both() -> None:
        await asyncio.gather(operation("a" * 32), operation("b" * 32))

    try:
        asyncio.run(both())
        records = telemetry.snapshot()
        roots = {r["request_id"]: r for r in records if r["kind"] == "http"}
        for child in [r for r in records if r["kind"] == "agent"]:
            assert child["trace_id"] == roots[child["request_id"]]["trace_id"]
            assert child["run_id"] == "run-" + child["request_id"]
        assert roots["a" * 32]["trace_id"] != roots["b" * 32]["trace_id"]
    finally:
        telemetry.close()


def test_memory_and_observer_backpressure_are_bounded() -> None:
    entered, unblock = threading.Event(), threading.Event()

    def blocked(record: dict[str, Any]) -> None:
        entered.set()
        unblock.wait(2)
        record["private"] = "observer-mutated"
        raise RuntimeError("observer-private")

    telemetry = Telemetry(observer=blocked, max_records=2)
    try:
        with telemetry.span("http", "http.request"):
            pass
        assert entered.wait(1)
        start = time.monotonic()
        for _ in range(10):
            with telemetry.span("http", "http.request"):
                pass
        assert time.monotonic() - start < 1
        assert len(telemetry.snapshot()) == 2
        assert telemetry.records_dropped == 9 and telemetry.observer_dropped > 0
        assert not telemetry.drain(0.01)
        unblock.set()
        assert telemetry.drain(2)
        assert telemetry.observer_failures > 0
        assert "observer-mutated" not in json.dumps(telemetry.snapshot())
    finally:
        unblock.set()
        telemetry.close()


def test_receipts_are_one_use_expiring_and_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1000.0]
    monkeypatch.setattr("app.observability.core.time.monotonic", lambda: clock[0])
    telemetry = Telemetry()
    try:
        with telemetry.span("http", "http.request", request_id="a" * 32) as event:
            receipt = telemetry.issue_receipt(event)
            assert receipt
            assert telemetry.consume_receipt(receipt) is not None
            assert telemetry.consume_receipt(receipt) is None
            stale = telemetry.issue_receipt(event)
            assert stale
            clock[0] += 301
            assert telemetry.consume_receipt(stale) is None
            for _ in range(200):
                assert telemetry.issue_receipt(event)
            assert telemetry.issue_receipt(event) is None
    finally:
        telemetry.close()


def test_exporter_failure_is_diagnostic_only(monkeypatch: pytest.MonkeyPatch) -> None:
    telemetry = Telemetry()

    def fail(_: object) -> None:
        raise OSError("secret-storage-error")

    monkeypatch.setattr(telemetry, "_record", fail)
    try:
        with telemetry.span("http", "http.request"):
            result = 2 + 2
        assert result == 4 and telemetry.export_failures == 1
        assert telemetry.snapshot() == []
    finally:
        telemetry.close()


def test_expired_records_are_pruned_and_health_reports_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [10.0]
    monkeypatch.setattr("app.observability.core.time.monotonic", lambda: clock[0])
    telemetry = Telemetry(record_ttl_seconds=5)
    try:
        with telemetry.span("http", "http.request"):
            pass
        assert telemetry.health()["records_retained"] == 1
        clock[0] = 16.0
        assert telemetry.snapshot() == []
        assert telemetry.health()["records_expired"] == 1
    finally:
        telemetry.close()
