"""Bounded, schema-allowlisted OpenTelemetry records with isolated local sinks."""

from __future__ import annotations

import asyncio
import copy
import math
import re
import secrets
import threading
import time
import warnings
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from queue import Empty, Full, Queue
from typing import Any

from opentelemetry.context import Context
from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import (
    ReadableSpan,
    SpanLimits,
    SynchronousMultiSpanProcessor,
    Tracer,
    TracerProvider,
)
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.sdk.util.instrumentation import (
    InstrumentationInfo,
    InstrumentationScope,
)
from opentelemetry.trace import (
    Link,
    Span,
    SpanContext,
    Status,
    StatusCode,
    TraceFlags,
    set_span_in_context,
)

SCHEMA = "opspilot-telemetry-v1"
RELEASE = re.compile(r"(?:git:[0-9a-f]{40}|sha256:[0-9a-f]{64}|local-unversioned)")
IDENTIFIER = re.compile(r"[0-9a-f]{32}")
RUN = re.compile(r"run-[0-9a-f]{32}")
KINDS = frozenset({"http", "model", "retrieval", "tool", "agent", "browser"})
NAMES = frozenset(
    {
        "http.request",
        "backend.operation",
        "model.generate",
        "retrieval.search",
        "retrieval.snapshot",
        "agent.enqueue",
        "agent.run",
        "agent.step",
        "tool.execute",
        "browser.exception",
        "browser.unhandled_rejection",
        "browser.render_exception",
        "browser.network_failure",
    }
)
STATUSES = frozenset({"ok", "error", "cancelled", "unavailable"})
ERRORS = frozenset(
    {
        "backend_timeout",
        "backend_error",
        "request_rejected",
        "model_timeout",
        "model_unavailable",
        "model_rejected",
        "dependency_unavailable",
        "cancelled",
        "browser_exception",
        "unhandled_rejection",
        "render_exception",
        "network_failure",
    }
)
ENUMS = {
    "http.method": frozenset(
        {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "OTHER"}
    ),
    "prompt_version": frozenset({"supported-claims-v1"}),
    "model_version": frozenset(
        {"apac.amazon.nova-lite-v1:0", "custom-adapter", "not-configured"}
    ),
    "retrieval_version": frozenset(
        {"sha256-word-count-v1", "authorized-policy-snapshot-v1"}
    ),
    "graph_version": frozenset({"order-support-graph-v1"}),
    "tool_name": frozenset({"evaluate_delay_rule", "create_mock_ticket"}),
    "phase": frozenset(
        {
            "route",
            "retrieve",
            "tool",
            "confirmation",
            "completed",
            "failed",
            "cancelled",
        }
    ),
    "association": frozenset({"recent_request"}),
    "invocation_kind": frozenset({"provider", "rehearsal", "not_attempted", "unknown"}),
}
ROUTES = frozenset(
    {
        "/api/health",
        "/api/ready",
        "/api/auth/status",
        "/api/auth/login",
        "/api/auth/callback",
        "/api/auth/logout",
        "/api/me",
        "/api/orders/{order_id}",
        "/api/orders/{order_id}/evidence",
        "/api/orders/{order_id}/answer",
        "/api/policies",
        "/api/policies/{document_id}/{version}",
        "/api/retrieval/policies",
        "/api/tickets/{ticket_id}",
        "/api/agent/runs",
        "/api/agent/runs/{run_id}",
        "/api/agent/runs/{run_id}/events",
        "/api/agent/runs/{run_id}/cancel",
        "/api/agent/runs/{run_id}/draft",
        "/api/agent/runs/{run_id}/confirm",
        "/api/agent/runs/{run_id}/action",
        "/api/analytics/service-metrics",
        "/api/__lab/backend-timeout",
        "/auth",
        "/workbench",
        "/analytics",
        "/",
        "unmatched",
    }
)
_ACTIVE: ContextVar[Telemetry | None] = ContextVar("opspilot_telemetry", default=None)
_HANDLE: ContextVar[SpanHandle | None] = ContextVar("opspilot_span", default=None)


def safe_attribute(key: str, value: object) -> bool:
    if key in ENUMS:
        return type(value) is str and value in ENUMS[key]
    if key == "http.route":
        return type(value) is str and value in ROUTES
    if key in {"rehearsal", "attempted"}:
        return type(value) is bool
    if key == "http.status_code":
        return type(value) is int and 100 <= value <= 599
    if key in {"input_tokens", "output_tokens", "result_count", "step", "attempt"}:
        return value is None or (type(value) is int and 0 <= value <= 2**31 - 1)
    if key == "state_version":
        return type(value) is int and value == 1
    if key == "linked_trace_id":
        return type(value) is str and IDENTIFIER.fullmatch(value) is not None
    if key == "linked_span_id":
        return type(value) is str and re.fullmatch(r"[0-9a-f]{16}", value) is not None
    return False


@dataclass
class SpanHandle:
    owner: Telemetry | None = None
    sdk_span: Span | None = None
    request_id: str | None = None
    run_id: str | None = None
    parent: SpanHandle | None = None
    kind: str | None = None

    @property
    def trace_id(self) -> str | None:
        if self.sdk_span is None:
            return None
        context = self.sdk_span.get_span_context()
        return f"{context.trace_id:032x}" if context.is_valid else None

    @property
    def span_id(self) -> str | None:
        if self.sdk_span is None:
            return None
        context = self.sdk_span.get_span_context()
        return f"{context.span_id:016x}" if context.is_valid else None

    def attribute(self, key: str, value: object) -> None:
        if self.sdk_span is None or not safe_attribute(key, value):
            return
        if value is not None:
            self.sdk_span.set_attribute("data." + key, value)  # type: ignore[arg-type]

    def outcome(self, status: str, error_code: str | None = None) -> None:
        if self.sdk_span is None or status not in STATUSES:
            return
        if error_code is not None and error_code not in ERRORS:
            return
        self.sdk_span.set_attribute("status", status)
        if error_code is not None:
            self.sdk_span.set_attribute("error_code", error_code)
        self.sdk_span.set_status(
            Status(
                StatusCode.ERROR
                if status in {"error", "unavailable"}
                else StatusCode.OK
            )
        )

    def attach_run(self, run_id: str) -> None:
        """Only call after successful authorization of a server-generated run."""
        if RUN.fullmatch(run_id) is None:
            return
        self.run_id = run_id
        if self.sdk_span is not None:
            self.sdk_span.set_attribute("run_id", run_id)


class _Exporter(SpanExporter):
    def __init__(self, owner: Telemetry) -> None:
        self.owner = owner

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            for item in spans:
                self.owner._record(item)
        except Exception:
            self.owner.export_failures += 1
            return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None


@dataclass(frozen=True)
class Receipt:
    expires: float
    request_id: str
    trace_id: str
    span_id: str
    run_id: str | None


class Telemetry:
    """Opt-in process-local diagnostics; exported only by explicit snapshot reads.

    The observer is serviced by a bounded daemon queue. Slow, failing or absent
    diagnostics cannot block the business request. No credentials or external
    destination configuration is consulted or created.
    """

    def __init__(
        self,
        release_id: str = "local-unversioned",
        *,
        origin: str | None = None,
        observer: Callable[[dict[str, Any]], None] | None = None,
        max_records: int = 512,
        rehearsal: bool = False,
        record_ttl_seconds: int = 900,
    ) -> None:
        if (
            RELEASE.fullmatch(release_id) is None
            or not 1 <= max_records <= 4096
            or type(rehearsal) is not bool
            or type(record_ttl_seconds) is not int
            or not 1 <= record_ttl_seconds <= 3600
        ):
            raise ValueError("Invalid local telemetry configuration")
        self.release_id, self.origin, self.rehearsal = release_id, origin, rehearsal
        self.record_ttl_seconds = record_ttl_seconds
        self._records: deque[tuple[float, dict[str, Any]]] = deque(maxlen=max_records)
        self.records_expired = 0
        self._lock = threading.Lock()
        self._receipts: dict[str, Receipt] = {}
        self._intake_times: deque[float] = deque()
        self._issue_times: deque[float] = deque()
        self._observer = observer
        self._queue: Queue[dict[str, Any]] = Queue(maxsize=max_records)
        self._stopped = threading.Event()
        self.records_dropped = self.observer_dropped = self.observer_failures = (
            self.export_failures
        ) = 0
        resource = Resource({"service.name": "opspilot", "service.version": release_id})
        limits = SpanLimits(
            max_attributes=32,
            max_span_attributes=32,
            max_events=0,
            max_event_attributes=0,
            max_links=1,
            max_link_attributes=0,
            max_attribute_length=160,
            max_span_attribute_length=160,
        )
        processor = SynchronousMultiSpanProcessor()  # type: ignore[no-untyped-call]
        ids = RandomIdGenerator()
        processor.add_span_processor(SimpleSpanProcessor(_Exporter(self)))
        self._provider = TracerProvider(
            sampler=ALWAYS_ON,
            resource=resource,
            shutdown_on_exit=False,
            span_limits=limits,
            active_span_processor=processor,
            id_generator=ids,
            meter_provider=NoOpMeterProvider(),
        )
        # This explicit memory-only SDK tracer does not consult the process-wide
        # OTEL_SDK_DISABLED guard used to suppress framework/global exporters.
        # Never change that guard or install this provider globally. Constructing
        # the documented pinned SDK Tracer also avoids ambient configurators and
        # global metric providers. The dedicated provider owns shutdown/flush.
        # SDK 1.45.1 still requires legacy instrumentation_info alongside scope.
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                category=DeprecationWarning,
                message="You should use InstrumentationScope.*",
            )
            instrumentation = InstrumentationInfo("opspilot.safe", "1")
        self._tracer = Tracer(
            ALWAYS_ON,
            resource,
            processor,
            ids,
            instrumentation,
            limits,
            InstrumentationScope("opspilot.safe", "1"),
            meter_provider=NoOpMeterProvider(),
        )
        self._thread: threading.Thread | None = None
        if observer is not None:
            self._thread = threading.Thread(
                target=self._observe, daemon=True, name="opspilot-local-diagnostics"
            )
            self._thread.start()

    def _observe(self) -> None:
        while not self._stopped.is_set() or not self._queue.empty():
            try:
                record = self._queue.get(timeout=0.05)
            except Empty:
                continue
            try:
                if self._observer is not None:
                    self._observer(record)
            except Exception:
                self.observer_failures += 1
            finally:
                self._queue.task_done()

    def _record(self, item: ReadableSpan) -> None:
        context = item.context
        attrs = dict(item.attributes or {})
        if context is None or item.start_time is None or item.end_time is None:
            return
        duration = max(0.0, (item.end_time - item.start_time) / 1_000_000)
        if not math.isfinite(duration):
            return
        record = {
            "schema_version": SCHEMA,
            "timestamp": datetime.fromtimestamp(item.end_time / 1e9, UTC).isoformat(),
            "trace_id": f"{context.trace_id:032x}",
            "span_id": f"{context.span_id:016x}",
            "parent_span_id": f"{item.parent.span_id:016x}" if item.parent else None,
            "request_id": attrs.get("request_id"),
            "run_id": attrs.get("run_id"),
            "release_id": self.release_id,
            "kind": attrs.get("kind"),
            "name": item.name,
            "status": attrs.get("status", "ok"),
            "error_code": attrs.get("error_code"),
            "duration_ms": round(duration, 3),
            "attributes": {
                key[5:]: value
                for key, value in attrs.items()
                if key.startswith("data.") and safe_attribute(key[5:], value)
            },
        }
        with self._lock:
            self._prune_records(time.monotonic())
            if len(self._records) == self._records.maxlen:
                self.records_dropped += 1
            self._records.append((time.monotonic() + self.record_ttl_seconds, record))
        if self._observer is not None:
            try:
                self._queue.put_nowait(copy.deepcopy(record))
            except Full:
                self.observer_dropped += 1

    @contextmanager
    def activate(self) -> Iterator[None]:
        token = _ACTIVE.set(self)
        try:
            yield
        finally:
            _ACTIVE.reset(token)

    @contextmanager
    def span(
        self,
        kind: str,
        name: str,
        *,
        request_id: str | None = None,
        run_id: str | None = None,
        attributes: dict[str, object] | None = None,
        linked: Receipt | None = None,
    ) -> Iterator[SpanHandle]:
        if kind not in KINDS or name not in NAMES or self._stopped.is_set():
            yield SpanHandle()
            return
        parent = _HANDLE.get() if _ACTIVE.get() is self else None
        request_id = request_id or (parent.request_id if parent else None)
        run_id = run_id or (parent.run_id if parent else None)
        try:
            sdk_context = (
                set_span_in_context(parent.sdk_span)
                if parent and parent.sdk_span
                else Context()
            )
            links = []
            if linked is not None:
                sdk_context = Context()
                links = [
                    Link(
                        SpanContext(
                            int(linked.trace_id, 16),
                            int(linked.span_id, 16),
                            False,
                            TraceFlags(1),
                        )
                    )
                ]
            sdk = self._tracer.start_span(
                name,
                context=sdk_context,
                links=links,
                record_exception=False,
                set_status_on_exception=False,
            )
            handle = SpanHandle(self, sdk, parent=parent, kind=kind)
            sdk.set_attribute("kind", kind)
            sdk.set_attribute("status", "ok")
            if request_id and IDENTIFIER.fullmatch(request_id):
                handle.request_id = request_id
                sdk.set_attribute("request_id", request_id)
            if run_id:
                handle.attach_run(run_id)
            handle.attribute("rehearsal", self.rehearsal)
            for key, value in (attributes or {}).items():
                if key != "rehearsal":
                    handle.attribute(key, value)
        except Exception:
            yield SpanHandle()
            return
        active_token, handle_token = _ACTIVE.set(self), _HANDLE.set(handle)
        try:
            yield handle
        except BaseException as error:
            handle.outcome("cancelled", "cancelled") if isinstance(
                error, asyncio.CancelledError
            ) else handle.outcome(
                "error",
                "backend_timeout"
                if isinstance(error, TimeoutError)
                else "dependency_unavailable",
            )
            raise
        finally:
            _HANDLE.reset(handle_token)
            _ACTIVE.reset(active_token)
            try:
                sdk.end()
            except Exception:
                self.export_failures += 1

    def issue_receipt(self, handle: SpanHandle) -> str | None:
        if not handle.request_id or not handle.trace_id or not handle.span_id:
            return None
        now = time.monotonic()
        with self._lock:
            self._receipts = {
                key: value
                for key, value in self._receipts.items()
                if value.expires > now
            }
            while self._issue_times and self._issue_times[0] <= now - 60:
                self._issue_times.popleft()
            if len(self._receipts) >= 1024 or len(self._issue_times) >= 200:
                return None
            value = secrets.token_hex(32)
            self._receipts[value] = Receipt(
                now + 300,
                handle.request_id,
                handle.trace_id,
                handle.span_id,
                handle.run_id,
            )
            self._issue_times.append(now)
            return value

    def consume_receipt(self, value: str) -> Receipt | None:
        if re.fullmatch(r"[0-9a-f]{64}", value) is None:
            return None
        now = time.monotonic()
        with self._lock:
            while self._intake_times and self._intake_times[0] <= now - 60:
                self._intake_times.popleft()
            if len(self._intake_times) >= 30:
                return None
            self._intake_times.append(now)
            receipt = self._receipts.pop(value, None)
        return receipt if receipt is not None and receipt.expires > now else None

    def _prune_records(self, now: float) -> None:
        while self._records and self._records[0][0] <= now:
            self._records.popleft()
            self.records_expired += 1

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            self._prune_records(time.monotonic())
            return copy.deepcopy([record for _, record in self._records])

    def health(self) -> dict[str, int]:
        with self._lock:
            self._prune_records(time.monotonic())
            return {
                "records_retained": len(self._records),
                "records_dropped": self.records_dropped,
                "records_expired": self.records_expired,
                "record_ttl_seconds": self.record_ttl_seconds,
                "observer_queued": self._queue.qsize(),
                "observer_dropped": self.observer_dropped,
                "observer_failures": self.observer_failures,
                "export_failures": self.export_failures,
            }

    def drain(self, timeout: float = 2.0) -> bool:
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.005)
        return self._queue.unfinished_tasks == 0

    def close(self) -> None:
        self._stopped.set()
        self._provider.shutdown()
        with self._lock:
            self._receipts.clear()


def current() -> Telemetry | None:
    return _ACTIVE.get()


def attach_run(run_id: str) -> None:
    handle = _HANDLE.get()
    if handle is not None:
        handle.attach_run(run_id)


def workflow_outcome(status: str) -> None:
    """Classify a durable worker outcome without copying stored error details."""
    handle = _HANDLE.get()
    while handle is not None:
        if handle.kind == "agent":
            if status == "failed":
                handle.outcome("error", "dependency_unavailable")
            elif status == "cancelled":
                handle.outcome("cancelled", "cancelled")
        handle = handle.parent


@contextmanager
def span(kind: str, name: str, **kwargs: Any) -> Iterator[SpanHandle]:
    telemetry = current()
    if telemetry is None:
        yield SpanHandle()
    else:
        with telemetry.span(kind, name, **kwargs) as handle:
            yield handle
