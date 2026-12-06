"""Real local notification receipts, recovery evidence and honest usage accounting."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.observability.alerts import LocalAlertMonitor, MemoryAlertReceiver
from app.observability.cost import CostLedger


class Clock:
    def __init__(self) -> None:
        self.at = datetime(2026, 10, 29, 3, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.at

    def advance(self, seconds: int) -> None:
        self.at += timedelta(seconds=seconds)


def event(
    clock: Clock,
    identifier: int,
    *,
    kind: str = "http",
    status: str = "error",
    rehearsal: bool = True,
    offset: int = 0,
) -> dict[str, Any]:
    return {
        "schema_version": "opspilot-telemetry-v1",
        "timestamp": (clock() + timedelta(seconds=offset)).isoformat(),
        "trace_id": f"{identifier:032x}",
        "span_id": f"{identifier:016x}",
        "request_id": f"{identifier:032x}",
        "run_id": None,
        "release_id": "local-unversioned",
        "kind": kind,
        "name": {
            "http": "http.request",
            "model": "model.generate",
            "browser": "browser.exception",
        }[kind],
        "status": status,
        "error_code": None
        if status == "ok"
        else {
            "http": "backend_timeout",
            "model": "model_timeout",
            "browser": "browser_exception",
        }[kind],
        "duration_ms": 12.5,
        "attributes": {"rehearsal": rehearsal},
    }


def test_real_receiver_receipt_matches_trigger_and_ignores_private_fields() -> None:
    clock = Clock()
    receiver = MemoryAlertReceiver(clock=clock)
    monitor = LocalAlertMonitor(receiver, clock=clock)
    first = event(clock, 1)
    first.update({"exception": "private-input-canary", "token": "private-token-canary"})
    first["attributes"]["prompt"] = "private-prompt-canary"
    monitor.observe(first)
    assert receiver.snapshot() == []
    second = event(clock, 2)
    monitor.observe(second)
    received = receiver.snapshot()
    assert len(received) == 1
    assert received == monitor.snapshot()["receipts"]
    notification = received[0]["notification"]
    assert notification["state"] == "firing"
    assert notification["correlation"]["trace_id"] == second["trace_id"]
    assert notification["delivery_scope"] == "local_receiver_only"
    assert notification["rehearsal"] is True
    assert "private-" not in json.dumps(monitor.snapshot())


def test_duplicate_and_nested_request_spans_cannot_manufacture_threshold() -> None:
    clock = Clock()
    monitor = LocalAlertMonitor(clock=clock)
    first = event(clock, 1)
    monitor.observe(first)
    monitor.observe(first)
    nested = event(clock, 2)
    nested["name"] = "backend.operation"
    monitor.observe(nested)
    rejected = event(clock, 3)
    rejected["error_code"] = "request_rejected"
    monitor.observe(rejected)
    assert monitor.snapshot()["receipts"] == []
    assert monitor.snapshot()["counters"]["duplicate_records"] == 1
    monitor.observe(event(clock, 4))
    assert len(monitor.snapshot()["receipts"]) == 1


def test_window_expiry_is_not_recovery_and_stale_success_cannot_resolve() -> None:
    clock = Clock()
    monitor = LocalAlertMonitor(clock=clock)
    old_success = event(clock, 1, status="ok", offset=-10)
    monitor.observe(old_success)
    monitor.observe(event(clock, 2))
    monitor.observe(event(clock, 3))
    assert not monitor.record_recovery(
        "http",
        "local-unversioned",
        old_success["trace_id"],
        old_success["request_id"],
        rehearsal=True,
    )
    clock.advance(61)
    state = monitor.snapshot()
    assert state["incidents"][0]["state"] == "firing"
    assert state["incidents"][0]["recovery"] is None
    assert not monitor.record_recovery(
        "http", "local-unversioned", "f" * 32, rehearsal=True
    )
    successful = event(clock, 4, status="ok")
    monitor.observe(successful)
    assert monitor.record_recovery(
        "http",
        "local-unversioned",
        successful["trace_id"],
        successful["request_id"],
        rehearsal=True,
    )
    assert monitor.snapshot()["receipts"][-1]["notification"]["state"] == "recovered"
    assert monitor.snapshot()["incidents"][0]["state"] == "recovered"


def test_delivery_failure_is_counted_and_retry_waits_for_cooldown() -> None:
    clock = Clock()
    receiver = MemoryAlertReceiver(clock=clock)
    attempts = 0

    def flaky(notification: dict[str, Any]) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("sensitive sink detail must not escape")
        return receiver(notification)

    monitor = LocalAlertMonitor(flaky, cooldown_seconds=10, clock=clock)
    monitor.observe(event(clock, 1))
    monitor.observe(event(clock, 2))
    assert attempts == 1
    assert monitor.snapshot()["incidents"][0]["delivery_pending"] is True
    monitor.observe(event(clock, 3))
    assert attempts == 1
    clock.advance(11)
    monitor.observe(event(clock, 4))
    assert attempts == 2
    assert monitor.snapshot()["incidents"][0]["delivery_pending"] is False
    assert monitor.snapshot()["counters"]["delivery_failures"] == 1
    assert "sensitive" not in json.dumps(monitor.snapshot())


def test_recovery_delivery_failure_is_not_falsely_delivered_or_busy_retried() -> None:
    clock = Clock()
    receiver = MemoryAlertReceiver(clock=clock)
    failed = False

    def fail_recovery(notification: dict[str, Any]) -> str:
        nonlocal failed
        if notification["state"] == "recovered" and not failed:
            failed = True
            raise OSError("local receiver unavailable")
        return receiver(notification)

    monitor = LocalAlertMonitor(fail_recovery, cooldown_seconds=10, clock=clock)
    monitor.observe(event(clock, 1))
    monitor.observe(event(clock, 2))
    clock.advance(1)
    good = event(clock, 3, status="ok")
    monitor.observe(good)

    def recover() -> bool:
        return monitor.record_recovery(
            "http",
            "local-unversioned",
            good["trace_id"],
            good["request_id"],
            rehearsal=True,
        )

    assert not recover()
    assert monitor.snapshot()["incidents"][0]["delivery_pending"] is True
    assert not recover()
    clock.advance(11)
    assert recover()
    assert len(receiver.snapshot()) == 2


def test_future_stale_and_out_of_order_records_use_event_time() -> None:
    clock = Clock()
    monitor = LocalAlertMonitor(clock=clock)
    monitor.observe(event(clock, 1, offset=6))
    monitor.observe(event(clock, 2, offset=-61))
    monitor.observe(event(clock, 3, offset=-2))
    monitor.observe(event(clock, 4, offset=-3))
    state = monitor.snapshot()
    assert state["counters"]["invalid_records"] == 1
    assert state["counters"]["stale_records"] == 1
    assert (
        state["receipts"][0]["notification"]["correlation"]["trace_id"] == f"{3:032x}"
    )
    assert (
        state["incidents"][0]["last_failure_at"]
        == event(clock, 3, offset=-2)["timestamp"]
    )


def test_resource_bounds_and_expiry_record_lost_coverage_without_recovery() -> None:
    clock = Clock()
    monitor = LocalAlertMonitor(
        threshold=1, max_groups=1, max_events=2, retention_seconds=60, clock=clock
    )
    monitor.observe(event(clock, 1))
    monitor.observe(event(clock, 2, kind="model"))
    monitor.observe(event(clock, 3, kind="browser"))
    state = monitor.snapshot()
    assert len(state["incidents"]) == 1
    assert state["counters"]["evicted_unresolved_incidents"] == 1
    assert state["counters"]["dropped_events"] == 1
    clock.advance(61)
    state = monitor.snapshot()
    assert state["incidents"] == []
    assert state["receipts"] == []
    assert state["counters"]["evicted_unresolved_incidents"] == 2
    assert isinstance(monitor.receiver, MemoryAlertReceiver)
    assert monitor.receiver.snapshot() == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("trace_id", "private"),
        ("run_id", "private"),
        ("timestamp", "2026-10-29"),
        ("duration_ms", float("nan")),
        ("duration_ms", True),
        ("release_id", "secret"),
    ],
)
def test_invalid_record_does_not_leak_or_raise(field: str, value: Any) -> None:
    clock = Clock()
    monitor = LocalAlertMonitor(clock=clock)
    record = event(clock, 1)
    record[field] = value
    monitor.observe(record)
    state = monitor.snapshot()
    assert state["counters"]["invalid_records"] == 1
    assert state["incidents"] == []


def model_event(clock: Clock, identifier: int, invocation: str) -> dict[str, Any]:
    record = event(
        clock,
        identifier,
        kind="model",
        status="ok",
        rehearsal=invocation == "rehearsal",
    )
    record["attributes"].update(
        {"invocation_kind": invocation, "attempted": invocation != "not_attempted"}
    )
    return record


def test_cost_keeps_synthetic_usage_reserved_budget_and_infrastructure_unknown() -> (
    None
):
    clock = Clock()
    ledger = CostLedger(clock=clock)
    synthetic = model_event(clock, 1, "rehearsal")
    synthetic["attributes"].update(
        {"input_tokens": 100, "output_tokens": 50, "reserved_tokens": 999}
    )
    ledger.observe(synthetic)
    ledger.observe(model_event(clock, 2, "not_attempted"))
    state = ledger.snapshot()
    assert state["model"]["provider_attempts_observed"] == 0
    assert state["model"]["rehearsal_attempts_observed"] == 1
    assert state["model"]["reported_input_tokens"] is None
    assert state["model"]["cost_usd"] is None
    assert state["infrastructure"]["cost_usd"] is None
    assert state["total_cost_usd"] is None
    assert "reserved_tokens" not in json.dumps(state)


def test_provider_usage_preserves_missing_denominator_and_deduplicates() -> None:
    clock = Clock()
    ledger = CostLedger(clock=clock)
    actual = model_event(clock, 1, "provider")
    actual["attributes"].update({"input_tokens": 100, "output_tokens": 0})
    ledger.observe(actual)
    ledger.observe(actual)
    missing = model_event(clock, 2, "provider")
    missing["attributes"]["input_tokens"] = True
    missing["attributes"]["reserved_tokens"] = 999
    ledger.observe(missing)
    state = ledger.snapshot()
    assert state["model"]["provider_attempts_observed"] == 2
    assert state["model"]["reported_input_tokens"] == 100
    assert state["model"]["reported_output_tokens"] == 0
    assert state["model"]["input_tokens_missing_calls"] == 1
    assert state["model"]["output_tokens_missing_calls"] == 1
    assert state["model"]["provider_usage_complete"] is False
    assert state["counters"]["duplicates"] == 1
    assert state["total_cost_usd"] is None


def test_cost_rejects_rehearsal_as_provider_and_bounds_retained_coverage() -> None:
    clock = Clock()
    ledger = CostLedger(clock=clock, capacity=1, retention_seconds=30)
    invalid = model_event(clock, 1, "provider")
    invalid["attributes"]["rehearsal"] = True
    ledger.observe(invalid)
    ledger.observe(model_event(clock, 2, "provider"))
    ledger.observe(model_event(clock, 3, "unknown"))
    state = ledger.snapshot()
    assert state["counters"]["invalid_records"] == 1
    assert state["counters"]["evicted_records"] == 1
    assert state["model"]["provider_attempts_observed"] == 0
    assert state["model"]["unknown_invocation_spans"] == 1
    clock.advance(31)
    state = ledger.snapshot()
    assert state["model"]["observed_model_spans"] == 0
    assert state["model"]["reported_input_tokens"] is None


def test_snapshots_are_detached_from_live_state() -> None:
    clock = Clock()
    monitor = LocalAlertMonitor(threshold=1, clock=clock)
    monitor.observe(event(clock, 1))
    state = monitor.snapshot()
    state["receipts"][0]["notification"]["state"] = "forged"
    assert monitor.snapshot()["receipts"][0]["notification"]["state"] == "firing"


def test_actual_otel_record_reaches_local_alert_receiver_and_cost_view() -> None:
    from app.observability import Telemetry

    receiver = MemoryAlertReceiver()
    monitor = LocalAlertMonitor(receiver, threshold=1)
    ledger = CostLedger()

    def observe(record: dict[str, Any]) -> None:
        monitor.observe(record)
        ledger.observe(record)

    telemetry = Telemetry(observer=observe, rehearsal=True)
    try:
        with telemetry.span(
            "model",
            "model.generate",
            request_id="a" * 32,
            attributes={
                "attempted": True,
                "invocation_kind": "rehearsal",
                "model_version": "custom-adapter",
            },
        ) as span:
            span.outcome("error", "model_timeout")
        assert telemetry.drain()
        records = telemetry.snapshot()
        assert len(records) == 1
        notification = receiver.snapshot()[0]["notification"]
        assert notification["correlation"]["trace_id"] == records[0]["trace_id"]
        assert notification["rehearsal"] is True
        assert ledger.snapshot()["model"]["provider_attempts_observed"] == 0
        assert ledger.snapshot()["model"]["rehearsal_attempts_observed"] == 1
        assert ledger.snapshot()["model"]["cost_usd"] is None
    finally:
        telemetry.close()
