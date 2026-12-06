"""A bounded usage view, never a fabricated price, bill or budget measurement."""

import copy
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any

from app.observability.alerts import Observation, utc_now


class CostLedger:
    """Separate provider usage, synthetic attempts, reservations and unknown costs."""

    def __init__(
        self,
        *,
        retention_seconds: int = 900,
        capacity: int = 1024,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if (
            type(retention_seconds) is not int
            or not 1 <= retention_seconds <= 3600
            or type(capacity) is not int
            or not 1 <= capacity <= 4096
        ):
            raise ValueError("Invalid local cost ledger bounds")
        self.retention_seconds = retention_seconds
        self.capacity = capacity
        self._clock = clock
        self._lock = threading.RLock()
        self._records: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self._counts = {"invalid_records": 0, "duplicates": 0, "evicted_records": 0}

    def _prune(self, now: datetime) -> None:
        cutoff = now - timedelta(seconds=self.retention_seconds)
        for key, record in list(self._records.items()):
            if record["at"] < cutoff:
                del self._records[key]
                self._counts["evicted_records"] += 1

    def observe(self, record: Mapping[str, Any]) -> None:
        try:
            observed = Observation.from_record(record)
            if observed.kind != "model" or observed.name != "model.generate":
                return
            with self._lock:
                now = self._clock()
                self._prune(now)
                if (
                    not now - timedelta(seconds=self.retention_seconds)
                    <= observed.at
                    <= now + timedelta(seconds=5)
                ):
                    self._counts["invalid_records"] += 1
                    return
                identity = (observed.trace_id, observed.span_id)
                if identity in self._records:
                    self._counts["duplicates"] += 1
                    return
                attrs = record["attributes"]
                invoked = attrs.get("invocation_kind", "unknown")
                attempted = attrs.get("attempted")
                if (
                    invoked not in {"provider", "rehearsal", "not_attempted", "unknown"}
                    or type(attempted) is not bool
                    or invoked == "provider"
                    and (observed.rehearsal or not attempted)
                    or invoked == "rehearsal"
                    and not observed.rehearsal
                    or invoked == "not_attempted"
                    and attempted
                ):
                    self._counts["invalid_records"] += 1
                    return
                tokens: dict[str, int | None] = {}
                for key in ("input_tokens", "output_tokens"):
                    value = attrs.get(key)
                    tokens[key] = (
                        value
                        if type(value) is int and 0 <= value <= 10_000_000
                        else None
                    )
                if len(self._records) >= self.capacity:
                    self._records.popitem(last=False)
                    self._counts["evicted_records"] += 1
                self._records[identity] = {
                    "at": observed.at,
                    "invocation_kind": invoked,
                    "attempted": attempted,
                    "rehearsal": observed.rehearsal,
                    "status": observed.status,
                    **tokens,
                }
        except Exception:
            with self._lock:
                self._counts["invalid_records"] += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._prune(self._clock())
            records = list(self._records.values())
            provider = [
                item for item in records if item["invocation_kind"] == "provider"
            ]
            model: dict[str, Any] = {
                "observed_model_spans": len(records),
                "provider_attempts_observed": len(provider),
                "rehearsal_attempts_observed": sum(
                    item["invocation_kind"] == "rehearsal" and item["attempted"]
                    for item in records
                ),
                "not_attempted_spans": sum(
                    item["invocation_kind"] == "not_attempted" for item in records
                ),
                "unknown_invocation_spans": sum(
                    item["invocation_kind"] == "unknown" for item in records
                ),
                "cost_usd": None,
                "pricing_basis": None,
                "billing_period": None,
                "cost_status": "not_measured",
            }
            for token in ("input_tokens", "output_tokens"):
                reported = [item[token] for item in provider if item[token] is not None]
                model["reported_" + token] = sum(reported) if reported else None
                model[token + "_missing_calls"] = len(provider) - len(reported)
            model["provider_usage_complete"] = bool(provider) and all(
                item["input_tokens"] is not None and item["output_tokens"] is not None
                for item in provider
            )
            return copy.deepcopy(
                {
                    "schema_version": "opspilot-cost-ledger-v1",
                    "scope": "retained_local_observations_only",
                    "retention_seconds": self.retention_seconds,
                    "capacity": self.capacity,
                    "oldest_observed_at": (
                        min(item["at"] for item in records).isoformat()
                        if records
                        else None
                    ),
                    "counters": dict(self._counts),
                    "model": model,
                    "infrastructure": {
                        "cost_usd": None,
                        "resource_inventory": None,
                        "billing_period": None,
                        "measurement_source": None,
                        "cost_status": "not_measured",
                    },
                    "total_cost_usd": None,
                    "limits": (
                        "Observed attempt counts are not account-wide calls or bills. "
                        "Reserved tokens, synthetic usage and rate forecasts are not "
                        "actual provider usage. Missing measurements remain null; "
                        "retention and capacity can make this view incomplete."
                    ),
                }
            )
