"""Bounded local alert evaluation and receipt evidence, without external delivery."""

import copy
import math
import re
import threading
import uuid
from collections import OrderedDict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

_ID = re.compile(r"[0-9a-f]{32}")
_SPAN = re.compile(r"[0-9a-f]{16}")
_RUN = re.compile(r"run-[0-9a-f]{32}")
_RELEASE = re.compile(r"(?:git:[0-9a-f]{40}|sha256:[0-9a-f]{64}|local-unversioned)")
_KINDS = frozenset({"http", "model", "retrieval", "tool", "agent", "browser"})
_STATUSES = frozenset({"ok", "error", "cancelled", "unavailable"})
_SIGNAL_NAMES = {
    "http": frozenset({"http.request"}),
    "model": frozenset({"model.generate"}),
    "browser": frozenset(
        {
            "browser.exception",
            "browser.unhandled_rejection",
            "browser.render_exception",
            "browser.network_failure",
        }
    ),
}


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Observation:
    """The allowlisted correlation fields shared by alerts and the cost view."""

    at: datetime
    trace_id: str
    span_id: str
    request_id: str | None
    run_id: str | None
    release_id: str
    kind: str
    name: str
    status: str
    error_code: str | None
    rehearsal: bool

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "Observation":
        if record.get("schema_version") != "opspilot-telemetry-v1":
            raise ValueError("Unsupported telemetry schema")
        at = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
        attributes = record.get("attributes")
        if (
            at.tzinfo is None
            or at.utcoffset() != timedelta(0)
            or not isinstance(attributes, dict)
            or type(attributes.get("rehearsal")) is not bool
        ):
            raise ValueError("Invalid observation metadata")
        for key, pattern, optional in (
            ("trace_id", _ID, False),
            ("span_id", _SPAN, False),
            ("request_id", _ID, True),
            ("run_id", _RUN, True),
            ("release_id", _RELEASE, False),
        ):
            value = record.get(key)
            if optional and value is None:
                continue
            if type(value) is not str or pattern.fullmatch(value) is None:
                raise ValueError("Invalid observation identity")
        if record.get("kind") not in _KINDS or record.get("status") not in _STATUSES:
            raise ValueError("Invalid observation classification")
        duration = record.get("duration_ms")
        if (
            not isinstance(duration, (int, float))
            or isinstance(duration, bool)
            or not math.isfinite(duration)
            or duration < 0
        ):
            raise ValueError("Invalid observation duration")
        return cls(
            at=at,
            trace_id=record["trace_id"],
            span_id=record["span_id"],
            request_id=record.get("request_id"),
            run_id=record.get("run_id"),
            release_id=record["release_id"],
            kind=record["kind"],
            name=record.get("name", ""),
            status=record["status"],
            error_code=record.get("error_code"),
            rehearsal=attributes["rehearsal"],
        )

    def correlation(self) -> dict[str, str | None]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "request_id": self.request_id,
            "run_id": self.run_id,
        }


class MemoryAlertReceiver:
    """Record actual local receipt; this is not email, paging or cloud delivery."""

    def __init__(
        self,
        *,
        capacity: int = 128,
        retention_seconds: int = 900,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if (
            type(capacity) is not int
            or not 1 <= capacity <= 1024
            or type(retention_seconds) is not int
            or not 1 <= retention_seconds <= 3600
        ):
            raise ValueError("Invalid receipt capacity")
        self._records: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._lock = threading.RLock()
        self._clock = clock
        self.retention_seconds = retention_seconds

    def _prune(self) -> None:
        cutoff = self._clock() - timedelta(seconds=self.retention_seconds)
        self._records = deque(
            (item for item in self._records if item["received_at"] >= cutoff),
            maxlen=self._records.maxlen,
        )

    def __call__(self, notification: dict[str, Any]) -> str:
        receipt = "receipt-" + uuid.uuid4().hex
        with self._lock:
            self._prune()
            self._records.append(
                {
                    "receipt_id": receipt,
                    "received_at": self._clock(),
                    "notification": copy.deepcopy(notification),
                }
            )
        return receipt

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            self._prune()
            return copy.deepcopy(
                [
                    {
                        "receipt_id": item["receipt_id"],
                        "notification": item["notification"],
                    }
                    for item in self._records
                ]
            )


@dataclass
class _Incident:
    kind: str
    release_id: str
    rehearsal: bool
    last_activity: datetime
    failures: list[Observation] = field(default_factory=list)
    successes: list[Observation] = field(default_factory=list)
    last_failure: datetime | None = None
    alert_id: str | None = None
    state: str = "watching"
    last_attempt: datetime | None = None
    delivery_pending: bool = False
    recovery: Observation | None = None


class LocalAlertMonitor:
    """Observe a bounded local window; only an explicit successful check recovers."""

    def __init__(
        self,
        receiver: Callable[[dict[str, Any]], str] | None = None,
        *,
        threshold: int = 2,
        window_seconds: int = 60,
        cooldown_seconds: int = 60,
        retention_seconds: int = 900,
        max_groups: int = 32,
        max_events: int = 512,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        for value, lower, upper in (
            (threshold, 1, 100),
            (window_seconds, 1, 300),
            (cooldown_seconds, 1, 3600),
            (retention_seconds, window_seconds, 3600),
            (max_groups, 1, 128),
            (max_events, threshold, 4096),
        ):
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError("Invalid local alert bounds")
        self.receiver = (
            receiver
            if receiver is not None
            else MemoryAlertReceiver(retention_seconds=retention_seconds, clock=clock)
        )
        self.threshold = threshold
        self.window_seconds = window_seconds
        self.cooldown_seconds = cooldown_seconds
        self.retention_seconds = retention_seconds
        self.max_groups = max_groups
        self.max_events = max_events
        self._clock = clock
        self._lock = threading.RLock()
        self._groups: OrderedDict[tuple[str, str, bool], _Incident] = OrderedDict()
        self._seen: OrderedDict[tuple[str, str], datetime] = OrderedDict()
        self._receipts: deque[dict[str, Any]] = deque(maxlen=128)
        self._counts = {
            "invalid_records": 0,
            "stale_records": 0,
            "duplicate_records": 0,
            "delivery_failures": 0,
            "delivery_successes": 0,
            "evicted_groups": 0,
            "evicted_unresolved_incidents": 0,
            "dropped_events": 0,
        }

    def _evict(self, key: tuple[str, str, bool]) -> None:
        incident = self._groups.pop(key)
        self._counts["evicted_groups"] += 1
        if incident.state == "firing":
            self._counts["evicted_unresolved_incidents"] += 1

    def _prune(self, now: datetime) -> None:
        cutoff = now - timedelta(seconds=self.retention_seconds)
        for key, incident in list(self._groups.items()):
            if incident.last_activity < cutoff:
                self._evict(key)
        for seen_key, timestamp in list(self._seen.items()):
            if timestamp < cutoff:
                del self._seen[seen_key]
        self._receipts = deque(
            (
                item
                for item in self._receipts
                if datetime.fromisoformat(item["notification"]["recorded_at"]) >= cutoff
            ),
            maxlen=128,
        )
        for incident in self._groups.values():
            recent = now - timedelta(seconds=self.window_seconds)
            incident.failures = [
                item for item in incident.failures if item.at >= recent
            ]
            incident.successes = [
                item for item in incident.successes if item.at >= recent
            ]

    def observe(self, record: Mapping[str, Any]) -> None:
        """Observer failures never alter the request, run or model outcome."""
        try:
            observation = Observation.from_record(record)
            if observation.name not in _SIGNAL_NAMES.get(observation.kind, ()):
                return
            if (
                observation.kind == "http"
                and observation.error_code == "request_rejected"
            ):
                return
            with self._lock:
                now = self._clock()
                self._prune(now)
                if observation.at > now:
                    self._counts["invalid_records"] += 1
                    return
                if observation.at < now - timedelta(seconds=self.window_seconds):
                    self._counts["stale_records"] += 1
                    return
                identity = (observation.trace_id, observation.span_id)
                if identity in self._seen:
                    self._counts["duplicate_records"] += 1
                    return
                if len(self._seen) >= self.max_events:
                    self._counts["dropped_events"] += 1
                    return
                self._seen[identity] = now
                key = (
                    observation.kind,
                    observation.release_id,
                    observation.rehearsal,
                )
                if key not in self._groups:
                    if len(self._groups) >= self.max_groups:
                        self._evict(next(iter(self._groups)))
                    self._groups[key] = _Incident(*key, last_activity=now)
                incident = self._groups[key]
                incident.last_activity = now
                self._groups.move_to_end(key)
                if observation.status == "ok":
                    if (
                        incident.state in {"firing", "recovered"}
                        and incident.last_failure is not None
                        and observation.at > incident.last_failure
                    ):
                        incident.successes.append(observation)
                        incident.successes = incident.successes[-8:]
                    return
                if observation.status not in {"error", "unavailable"}:
                    return
                incident.failures.append(observation)
                incident.failures = sorted(incident.failures, key=lambda item: item.at)[
                    -self.threshold :
                ]
                incident.last_failure = max(
                    observation.at, incident.last_failure or observation.at
                )
                if len(incident.failures) < self.threshold:
                    return
                if incident.state != "firing":
                    incident.state = "firing"
                    incident.alert_id = "alert-" + uuid.uuid4().hex
                    incident.recovery = None
                    incident.last_attempt = None
                    incident.delivery_pending = True
                if (
                    incident.last_attempt is None
                    or (now - incident.last_attempt).total_seconds()
                    >= self.cooldown_seconds
                ):
                    self._deliver(incident, now)
        except Exception:
            with self._lock:
                self._counts["invalid_records"] += 1

    def _deliver(self, incident: _Incident, now: datetime) -> None:
        incident.last_attempt = now
        sample = incident.recovery or incident.failures[-1]
        notification = {
            "schema_version": "opspilot-local-alert-v1",
            "alert_id": incident.alert_id,
            "state": incident.state,
            "rule": incident.kind + "_failures",
            "release_id": incident.release_id,
            "rehearsal": incident.rehearsal,
            "recorded_at": now.isoformat(),
            "threshold": self.threshold,
            "window_seconds": self.window_seconds,
            "failure_count_capped_at_threshold": len(incident.failures),
            "correlation": sample.correlation(),
            "delivery_scope": "local_receiver_only",
        }
        try:
            receipt = self.receiver(copy.deepcopy(notification))
            if (
                type(receipt) is not str
                or re.fullmatch(r"receipt-[0-9a-f]{32}", receipt) is None
            ):
                raise ValueError("Invalid local receipt")
        except Exception:
            self._counts["delivery_failures"] += 1
            incident.delivery_pending = True
            return
        incident.delivery_pending = False
        self._counts["delivery_successes"] += 1
        self._receipts.append(
            {"receipt_id": receipt, "notification": copy.deepcopy(notification)}
        )

    def record_recovery(
        self,
        kind: str,
        release_id: str,
        verified_trace_id: str,
        verified_request_id: str | None = None,
        *,
        rehearsal: bool = False,
    ) -> bool:
        """Require a retained successful observation after the latest failure."""
        try:
            with self._lock:
                now = self._clock()
                self._prune(now)
                incident = self._groups.get((kind, release_id, rehearsal))
                if incident is None or incident.state not in {"firing", "recovered"}:
                    return False
                matches = [
                    item
                    for item in incident.successes
                    if item.trace_id == verified_trace_id
                    and item.request_id == verified_request_id
                    and incident.last_failure is not None
                    and item.at > incident.last_failure
                ]
                if not matches:
                    return False
                if incident.state == "recovered" and not incident.delivery_pending:
                    return True
                if (
                    incident.state == "recovered"
                    and incident.last_attempt is not None
                    and (now - incident.last_attempt).total_seconds()
                    < self.cooldown_seconds
                ):
                    return False
                incident.state = "recovered"
                incident.recovery = max(matches, key=lambda item: item.at)
                incident.last_activity = now
                self._deliver(incident, now)
                incident.failures.clear()
                return not incident.delivery_pending
        except Exception:
            return False

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._prune(self._clock())
            return {
                "schema_version": "opspilot-local-alert-state-v1",
                "scope": "bounded_local_process_view",
                "external_delivery": False,
                "retention_seconds": self.retention_seconds,
                "max_groups": self.max_groups,
                "max_dedup_keys": self.max_events,
                "threshold": self.threshold,
                "window_seconds": self.window_seconds,
                "cooldown_seconds": self.cooldown_seconds,
                "counters": dict(self._counts),
                "incidents": [
                    {
                        "kind": item.kind,
                        "release_id": item.release_id,
                        "rehearsal": item.rehearsal,
                        "alert_id": item.alert_id,
                        "state": item.state,
                        "delivery_pending": item.delivery_pending,
                        "last_failure_at": (
                            item.last_failure.isoformat() if item.last_failure else None
                        ),
                        "recovery": (
                            item.recovery.correlation() if item.recovery else None
                        ),
                    }
                    for item in self._groups.values()
                ],
                "receipts": copy.deepcopy(list(self._receipts)),
                "limits": (
                    "Elapsed windows and evictions never prove recovery. "
                    "Local receipts do not prove cloud or human notification."
                ),
            }
