"""Preserve failed samples and all model attempts in bounded workload accounting.

These helpers validate caller-supplied measurements. They do not authenticate a
provider bill, prove observation completeness or estimate infrastructure prices.
"""

import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

Outcome = Literal[
    "success", "failed", "timeout", "rate_limited", "cancelled", "not_run"
]
OUTCOMES: tuple[Outcome, ...] = (
    "success",
    "failed",
    "timeout",
    "rate_limited",
    "cancelled",
    "not_run",
)
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}\Z")
_MAX_SAMPLES = 10_000
_MAX_ATTEMPTS = 100_000


def _identifier(value: str) -> None:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError("Invalid measurement identifier")


def _money(value: Decimal) -> None:
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or value < 0
        or value > Decimal("1000000000")
    ):
        raise ValueError("Invalid monetary measurement")


def _text(value: str) -> None:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 500
        or any(ord(char) < 32 for char in value)
    ):
        raise ValueError("Invalid measurement provenance")


def _duration(value: float) -> None:
    if (
        type(value) not in (float, int)
        or not math.isfinite(value)
        or not 0 <= value <= 86_400_000
    ):
        raise ValueError("Invalid observation duration")


@dataclass(frozen=True, slots=True)
class Sample:
    """One declared sample; duration is elapsed observation time, in milliseconds."""

    sample_id: str
    outcome: Outcome
    duration_ms: float | None

    def __post_init__(self) -> None:
        _identifier(self.sample_id)
        if self.outcome not in OUTCOMES:
            raise ValueError("Invalid sample outcome")
        if self.outcome == "not_run":
            if self.duration_ms is not None:
                raise ValueError("An unstarted sample has no observed duration")
        elif self.duration_ms is None:
            raise ValueError("An attempted sample requires its observed duration")
        else:
            _duration(self.duration_ms)


def _p95(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def summarize_samples(
    samples: Sequence[Sample], *, expected_count: int, target_p95_ms: float
) -> dict[str, Any]:
    """Use the declared denominator; never pass a target through lost failures."""
    if type(expected_count) is not int or not 1 <= expected_count <= _MAX_SAMPLES:
        raise ValueError("Invalid declared sample count")
    _duration(target_p95_ms)
    if target_p95_ms == 0 or len(samples) > expected_count:
        raise ValueError("Invalid workload bounds")
    if any(not isinstance(sample, Sample) for sample in samples):
        raise ValueError("Invalid sample record")
    if len({sample.sample_id for sample in samples}) != len(samples):
        raise ValueError("Duplicate sample identifier")
    counts = Counter(sample.outcome for sample in samples)
    observed = [s.duration_ms for s in samples if s.duration_ms is not None]
    successful = [
        s.duration_ms
        for s in samples
        if s.outcome == "success" and s.duration_ms is not None
    ]
    all_p95, success_p95 = _p95(observed), _p95(successful)
    return {
        "expected_samples": expected_count,
        "recorded_samples": len(samples),
        "observed_samples": len(observed),
        "missing_samples": expected_count - len(samples),
        "outcome_counts": {outcome: counts[outcome] for outcome in OUTCOMES},
        "success_fraction": counts["success"] / expected_count,
        "percentile_method": "nearest_rank_ceil_0.95_n",
        "all_observed_p95_ms": all_p95,
        "successful_p95_ms": success_p95,
        "timeout_censored_samples": counts["timeout"],
        "target_p95_ms": target_p95_ms,
        "successful_latency_target_met": (
            success_p95 <= target_p95_ms if success_p95 is not None else None
        ),
        "target_met": (
            counts["success"] == expected_count
            and success_p95 is not None
            and success_p95 <= target_p95_ms
        ),
        "limits": (
            "Warm-up must be recorded separately before measurement. All-observed "
            "p95 includes errors, timeouts and cancellation elapsed times; a timeout "
            "is right-censored, not a completed task latency. Success-only p95 "
            "excludes failures and cannot establish whole-workload success. "
            "Missing and not-run samples remain in the declared denominator. "
            "These descriptive statistics do not establish production latency."
        ),
    }


@dataclass(frozen=True, slots=True)
class ModelAttempt:
    """A single invocation, including every retry of a failed or successful task."""

    task_id: str
    attempt_id: str
    model_id: str
    invocation_kind: Literal["provider", "rehearsal"]
    input_tokens: int | None
    output_tokens: int | None

    def __post_init__(self) -> None:
        for identifier in (self.task_id, self.attempt_id, self.model_id):
            _identifier(identifier)
        if self.invocation_kind not in {"provider", "rehearsal"}:
            raise ValueError("Invalid invocation kind")
        for value in (self.input_tokens, self.output_tokens):
            if value is not None and (
                type(value) is not int or not 0 <= value <= 10_000_000
            ):
                raise ValueError("Invalid provider token usage")


@dataclass(frozen=True, slots=True)
class TokenRates:
    """Caller-declared dated rates for one model, never an actual bill."""

    model_id: str
    input_usd_per_million: Decimal
    output_usd_per_million: Decimal
    source: str
    as_of: date

    def __post_init__(self) -> None:
        _identifier(self.model_id)
        _money(self.input_usd_per_million)
        _money(self.output_usd_per_million)
        _text(self.source)
        if type(self.as_of) is not date:
            raise ValueError("Invalid rate date")


@dataclass(frozen=True, slots=True)
class BillingAmount:
    """An unverified caller-supplied billed amount bound to a period/workload."""

    amount_usd: Decimal
    reference: str
    period_start: date
    period_end: date
    workload_id: str

    def __post_init__(self) -> None:
        _money(self.amount_usd)
        _text(self.reference)
        _identifier(self.workload_id)
        if (
            type(self.period_start) is not date
            or type(self.period_end) is not date
            or self.period_start > self.period_end
        ):
            raise ValueError("Invalid billing period")

    def record(self) -> dict[str, str]:
        return {
            "amount_usd": str(self.amount_usd),
            "reference": self.reference,
            "period_start": self.period_start.isoformat(),
            "period_end": self.period_end.isoformat(),
            "workload_id": self.workload_id,
            "authentication": "caller_supplied_not_authenticated",
        }


def model_cost_summary(
    attempts: Sequence[ModelAttempt],
    *,
    task_outcomes: Mapping[str, Outcome],
    workload_id: str,
    rates: TokenRates | None = None,
    model_bill: BillingAmount | None = None,
    total_environment_bill: BillingAmount | None = None,
) -> dict[str, Any]:
    """Keep estimates, attributed model bills and whole-environment bills separate.

    The caller must provide every declared task and every attempt in the same
    workload, including failures and retries. Bounded telemetry snapshots are not
    complete ledgers. Environment cost already includes model charges; never add
    the model bill to it again. Unknown bills remain null even with zero calls.
    """
    _identifier(workload_id)
    if not 1 <= len(task_outcomes) <= _MAX_SAMPLES or len(attempts) > _MAX_ATTEMPTS:
        raise ValueError("Invalid accounting bounds")
    for task_id, outcome in task_outcomes.items():
        _identifier(task_id)
        if outcome not in OUTCOMES:
            raise ValueError("Invalid task outcome")
    if any(not isinstance(attempt, ModelAttempt) for attempt in attempts):
        raise ValueError("Invalid model attempt record")
    if len({attempt.attempt_id for attempt in attempts}) != len(attempts):
        raise ValueError("Duplicate model attempt identifier")
    if any(
        attempt.task_id not in task_outcomes
        or task_outcomes[attempt.task_id] == "not_run"
        for attempt in attempts
    ):
        raise ValueError("Model attempt is outside the observed workload")
    for bill in (model_bill, total_environment_bill):
        if bill is not None and (
            not isinstance(bill, BillingAmount) or bill.workload_id != workload_id
        ):
            raise ValueError("Bill does not match workload")
    if (
        model_bill is not None
        and total_environment_bill is not None
        and (
            model_bill.period_start != total_environment_bill.period_start
            or model_bill.period_end != total_environment_bill.period_end
            or model_bill.amount_usd > total_environment_bill.amount_usd
        )
    ):
        raise ValueError("Model and total environment bills do not reconcile")
    provider = [a for a in attempts if a.invocation_kind == "provider"]
    if rates is not None and (
        not isinstance(rates, TokenRates)
        or any(attempt.model_id != rates.model_id for attempt in provider)
    ):
        raise ValueError("Rates do not match every provider attempt")
    successful_tasks = sum(outcome == "success" for outcome in task_outcomes.values())
    complete_usage = bool(provider) and all(
        a.input_tokens is not None and a.output_tokens is not None for a in provider
    )
    subtotal: Decimal | None = None
    if rates is not None and provider:
        subtotal = sum(
            (
                (
                    Decimal(a.input_tokens) * rates.input_usd_per_million
                    + Decimal(a.output_tokens) * rates.output_usd_per_million
                )
                / Decimal(1_000_000)
                for a in provider
                if a.input_tokens is not None and a.output_tokens is not None
            ),
            Decimal(0),
        )
    estimate = subtotal if complete_usage else None
    return {
        "workload_id": workload_id,
        "declared_tasks": len(task_outcomes),
        "successful_tasks": successful_tasks,
        "recorded_attempts": len(attempts),
        "provider_attempts": len(provider),
        "rehearsal_attempts": len(attempts) - len(provider),
        "provider_attempts_on_unsuccessful_tasks": sum(
            task_outcomes[a.task_id] != "success" for a in provider
        ),
        "provider_usage_complete": complete_usage,
        "missing_usage_attempts": sum(
            a.input_tokens is None or a.output_tokens is None for a in provider
        ),
        "reported_input_tokens": (
            sum(a.input_tokens for a in provider if a.input_tokens is not None)
            if any(a.input_tokens is not None for a in provider)
            else None
        ),
        "reported_output_tokens": (
            sum(a.output_tokens for a in provider if a.output_tokens is not None)
            if any(a.output_tokens is not None for a in provider)
            else None
        ),
        "known_complete_attempt_estimate_subtotal_usd": (
            str(subtotal) if subtotal is not None else None
        ),
        "estimated_model_cost_usd": str(estimate) if estimate is not None else None,
        "estimated_model_cost_per_success_usd": (
            str(estimate / successful_tasks)
            if estimate is not None and successful_tasks
            else None
        ),
        "rates": (
            {
                "model_id": rates.model_id,
                "input_usd_per_million": str(rates.input_usd_per_million),
                "output_usd_per_million": str(rates.output_usd_per_million),
                "source": rates.source,
                "as_of": rates.as_of.isoformat(),
                "status": "caller_declared_estimate_not_billing",
            }
            if rates is not None
            else None
        ),
        "model_bill": model_bill.record() if model_bill is not None else None,
        "billed_model_cost_per_success_usd": (
            str(model_bill.amount_usd / successful_tasks)
            if model_bill is not None and successful_tasks
            else None
        ),
        "total_environment_bill": (
            total_environment_bill.record()
            if total_environment_bill is not None
            else None
        ),
        "limits": (
            "All failed and retried provider attempts belong in the numerator. "
            "A zero-success denominator is undefined. Rehearsal tokens are not "
            "provider usage. A missing or incomplete rate/usage record is not "
            "zero cost. Rates are estimates, bills are caller-supplied and not "
            "authenticated here. The environment total includes model, compute, "
            "database, network, storage, monitoring and applicable tax charges; "
            "it is not inferred from model tokens. No calls does not prove a "
            "zero account bill. Budget alerts do not cap actual charges."
        ),
    }
