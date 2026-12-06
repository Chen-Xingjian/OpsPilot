"""Independent arithmetic examples for denominators, censoring and all-attempt cost."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.performance.measurement import (
    BillingAmount,
    ModelAttempt,
    Sample,
    TokenRates,
    model_cost_summary,
    summarize_samples,
)


def rates() -> TokenRates:
    return TokenRates(
        model_id="synthetic-test-rate",
        input_usd_per_million=Decimal("2"),
        output_usd_per_million=Decimal("4"),
        source="Test-only arithmetic rates; not a provider price",
        as_of=date(2026, 11, 1),
    )


def attempt(
    task_id: str,
    attempt_id: str,
    input_tokens: int | None = 100,
    output_tokens: int | None = 50,
    invocation_kind: Any = "provider",
) -> ModelAttempt:
    return ModelAttempt(
        task_id,
        attempt_id,
        "synthetic-test-rate",
        invocation_kind,
        input_tokens,
        output_tokens,
    )


def bill(amount: str, workload_id: str = "test-workload") -> BillingAmount:
    return BillingAmount(
        Decimal(amount),
        "Synthetic bill fixture; not actual charges",
        date(2026, 11, 1),
        date(2026, 11, 1),
        workload_id,
    )


def test_nearest_rank_has_known_200_and_60_sample_positions() -> None:
    for size, expected in ((200, 190), (60, 57)):
        samples = [Sample(str(i), "success", float(i)) for i in range(1, size + 1)]
        result = summarize_samples(samples, expected_count=size, target_p95_ms=1000)
        assert result["all_observed_p95_ms"] == expected
        assert result["successful_p95_ms"] == expected
        assert result["target_met"] is True


def test_fast_errors_do_not_pass_a_latency_target() -> None:
    samples = [Sample(str(i), "failed", 1.0) for i in range(200)]
    result = summarize_samples(samples, expected_count=200, target_p95_ms=1000)
    assert result["all_observed_p95_ms"] == 1
    assert result["successful_p95_ms"] is None
    assert result["successful_latency_target_met"] is None
    assert result["success_fraction"] == 0
    assert result["target_met"] is False


def test_timeout_and_cancellation_remain_observed_not_successful_latencies() -> None:
    result = summarize_samples(
        [
            Sample("1", "success", 10),
            Sample("2", "timeout", 20000),
            Sample("3", "cancelled", 500),
            Sample("4", "rate_limited", 2),
            Sample("5", "failed", 5),
        ],
        expected_count=5,
        target_p95_ms=1000,
    )
    assert result["all_observed_p95_ms"] == 20000
    assert result["successful_p95_ms"] == 10
    assert result["timeout_censored_samples"] == 1
    assert result["outcome_counts"] == {
        "success": 1,
        "failed": 1,
        "timeout": 1,
        "cancelled": 1,
        "rate_limited": 1,
        "not_run": 0,
    }
    assert result["success_fraction"] == 0.2
    assert result["target_met"] is False


def test_missing_and_preallocated_not_run_stay_in_declared_denominator() -> None:
    result = summarize_samples(
        [Sample("one", "success", 10), Sample("two", "not_run", None)],
        expected_count=200,
        target_p95_ms=1000,
    )
    assert result["missing_samples"] == 198
    assert result["outcome_counts"]["not_run"] == 1
    assert result["observed_samples"] == 1
    assert result["success_fraction"] == 1 / 200
    assert result["target_met"] is False


def test_empty_interrupted_workload_has_null_p95_not_zero() -> None:
    result = summarize_samples([], expected_count=60, target_p95_ms=20000)
    assert result["missing_samples"] == 60
    assert result["all_observed_p95_ms"] is None
    assert result["successful_p95_ms"] is None
    assert result["target_met"] is False


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1.0, True, "5"])
def test_nonfinite_or_untyped_sample_durations_are_refused(value: Any) -> None:
    with pytest.raises(ValueError, match="duration"):
        Sample("invalid", "success", value)


@pytest.mark.parametrize("outcome,duration", [("not_run", 0), ("success", None)])
def test_unstarted_and_attempted_duration_states_are_distinct(
    outcome: Any,
    duration: Any,
) -> None:
    with pytest.raises(ValueError):
        Sample("state", outcome, duration)


def test_duplicate_and_extra_samples_are_refused_without_silent_deduplication() -> None:
    repeated = [Sample("same", "failed", 10), Sample("same", "success", 1)]
    with pytest.raises(ValueError, match="Duplicate"):
        summarize_samples(repeated, expected_count=2, target_p95_ms=1000)
    with pytest.raises(ValueError, match="bounds"):
        summarize_samples(repeated, expected_count=1, target_p95_ms=1000)


@pytest.mark.parametrize("count", [0, -1, True, 10001, 1.0])
def test_invalid_declared_counts_cannot_change_denominator(count: Any) -> None:
    with pytest.raises(ValueError, match="count"):
        summarize_samples([], expected_count=count, target_p95_ms=1000)


def test_failed_task_and_retry_costs_are_included_before_success_division() -> None:
    result = model_cost_summary(
        [
            attempt("passed", "initial"),
            attempt("passed", "retry"),
            attempt("failed", "failed-call", 200, 100),
        ],
        task_outcomes={"passed": "success", "failed": "timeout"},
        workload_id="test-workload",
        rates=rates(),
    )
    # 0.0004 + 0.0004 + 0.0008 USD, divided by one successful task.
    assert Decimal(result["estimated_model_cost_usd"]) == Decimal("0.0016")
    assert Decimal(result["estimated_model_cost_per_success_usd"]) == Decimal("0.0016")
    assert result["reported_input_tokens"] == 400
    assert result["reported_output_tokens"] == 200
    assert result["provider_attempts"] == 3
    assert result["provider_attempts_on_unsuccessful_tasks"] == 1
    assert result["model_bill"] is None
    assert result["total_environment_bill"] is None


def test_zero_success_keeps_total_cost_but_per_success_is_undefined() -> None:
    result = model_cost_summary(
        [attempt("failed", "one")],
        task_outcomes={"failed": "failed"},
        workload_id="test-workload",
        rates=rates(),
        model_bill=bill("0.1"),
    )
    assert Decimal(result["estimated_model_cost_usd"]) == Decimal("0.0004")
    assert result["estimated_model_cost_per_success_usd"] is None
    assert result["billed_model_cost_per_success_usd"] is None


def test_missing_usage_does_not_become_zero_or_partial_total_cost() -> None:
    result = model_cost_summary(
        [attempt("passed", "known"), attempt("failed", "missing", None, 50)],
        task_outcomes={"passed": "success", "failed": "timeout"},
        workload_id="test-workload",
        rates=rates(),
    )
    assert result["provider_usage_complete"] is False
    assert result["missing_usage_attempts"] == 1
    assert Decimal(result["known_complete_attempt_estimate_subtotal_usd"]) == Decimal(
        "0.0004"
    )
    assert result["estimated_model_cost_usd"] is None
    assert result["estimated_model_cost_per_success_usd"] is None
    assert result["reported_input_tokens"] == 100
    assert result["reported_output_tokens"] == 100


def test_no_rates_never_produces_a_price_from_usage() -> None:
    result = model_cost_summary(
        [attempt("task", "one")],
        task_outcomes={"task": "success"},
        workload_id="test-workload",
    )
    assert result["provider_usage_complete"] is True
    assert result["estimated_model_cost_usd"] is None
    assert result["rates"] is None


def test_no_model_calls_does_not_claim_no_bill_or_free_cloud() -> None:
    result = model_cost_summary(
        [],
        task_outcomes={"template": "success"},
        workload_id="test-workload",
    )
    assert result["provider_attempts"] == 0
    assert result["reported_input_tokens"] is None
    assert result["estimated_model_cost_usd"] is None
    assert result["model_bill"] is None
    assert result["total_environment_bill"] is None


def test_rehearsal_tokens_never_count_as_provider_usage_or_estimated_cost() -> None:
    result = model_cost_summary(
        [attempt("fake", "synthetic", 1000000, 1000000, "rehearsal")],
        task_outcomes={"fake": "success"},
        workload_id="test-workload",
        rates=rates(),
    )
    assert result["rehearsal_attempts"] == 1
    assert result["provider_attempts"] == 0
    assert result["reported_input_tokens"] is None
    assert result["estimated_model_cost_usd"] is None


def test_bill_and_estimate_stay_separate_and_environment_is_not_double_counted() -> (
    None
):
    result = model_cost_summary(
        [attempt("task", "one")],
        task_outcomes={"task": "success"},
        workload_id="test-workload",
        rates=rates(),
        model_bill=bill("0.25"),
        total_environment_bill=bill("9.75"),
    )
    assert Decimal(result["estimated_model_cost_usd"]) == Decimal("0.0004")
    assert result["billed_model_cost_per_success_usd"] == "0.25"
    assert result["total_environment_bill"]["amount_usd"] == "9.75"
    assert result["model_bill"]["authentication"] == "caller_supplied_not_authenticated"


@pytest.mark.parametrize("kind", ["duplicate", "unknown-task", "unstarted-task"])
def test_inconsistent_attempts_are_refused(kind: str) -> None:
    attempts = [attempt("task", "same")]
    outcomes: Any = {"task": "success"}
    if kind == "duplicate":
        attempts.append(attempt("task", "same"))
    elif kind == "unknown-task":
        outcomes = {"different": "success"}
    else:
        outcomes = {"task": "not_run"}
    with pytest.raises(ValueError):
        model_cost_summary(
            attempts, task_outcomes=outcomes, workload_id="test-workload"
        )


@pytest.mark.parametrize(
    "value", [Decimal("NaN"), Decimal("Infinity"), Decimal("-1"), 0.1]
)
def test_nonfinite_negative_or_float_money_is_refused(value: Any) -> None:
    with pytest.raises(ValueError, match="monetary"):
        TokenRates("model", value, Decimal("1"), "Test only", date(2026, 11, 1))
    with pytest.raises(ValueError, match="monetary"):
        BillingAmount(
            value, "Test only", date(2026, 11, 1), date(2026, 11, 1), "workload"
        )


def test_rate_model_and_bill_workload_must_match() -> None:
    wrong = ModelAttempt("task", "one", "different-model", "provider", 1, 1)
    with pytest.raises(ValueError, match="Rates"):
        model_cost_summary(
            [wrong],
            task_outcomes={"task": "success"},
            workload_id="test-workload",
            rates=rates(),
        )
    with pytest.raises(ValueError, match="Bill"):
        model_cost_summary(
            [],
            task_outcomes={"task": "success"},
            workload_id="test-workload",
            model_bill=bill("1", "other"),
        )


def test_bills_require_same_period_and_total_at_least_model_amount() -> None:
    with pytest.raises(ValueError, match="reconcile"):
        model_cost_summary(
            [],
            task_outcomes={"task": "success"},
            workload_id="test-workload",
            model_bill=bill("3"),
            total_environment_bill=bill("2"),
        )
    different_period = BillingAmount(
        Decimal("10"),
        "Synthetic bill",
        date(2026, 10, 1),
        date(2026, 10, 31),
        "test-workload",
    )
    with pytest.raises(ValueError, match="reconcile"):
        model_cost_summary(
            [],
            task_outcomes={"task": "success"},
            workload_id="test-workload",
            model_bill=bill("3"),
            total_environment_bill=different_period,
        )
