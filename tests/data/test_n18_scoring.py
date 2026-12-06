"""Synthetic scorer faults; no runtime, human rating or judge execution proof."""

from copy import deepcopy
from typing import Any

import pytest
from evals.contracts import (
    HUMAN_DIMENSIONS,
    Observation,
    Task,
    observation_digest,
    parse_tasks,
    task_digest,
)
from evals.scoring import calibrate_judge, score_run
from pydantic import ValidationError

type Record = dict[str, Any]


def task(number: int = 1, *, human: bool = False) -> Record:
    return {
        "id": f"N18-DEV-{number:03}",
        "split": "development",
        "category": "order_facts",
        "origin_group": "unit-test-origin",
        "scenario_id": "unit_test_only",
        "provenance": {
            "source_ids": ["unit-test-source"],
            "entity_ids": ["unit-test-entity"],
            "template_ids": ["unit-test-template"],
            "derived_from": [],
        },
        "inputs": {},
        "checks": [{"id": "value", "path": "value", "operator": "eq", "expected": 2}],
        "required_human_dimensions": list(HUMAN_DIMENSIONS) if human else [],
    }


def observation(
    number: int = 1, *, status: str = "completed", facts: Record | None = None
) -> Record:
    return {
        "task_id": f"N18-DEV-{number:03}",
        "arm": "deterministic_local",
        "attempt": 1,
        "status": status,
        "facts": {"value": 2} if facts is None else facts,
        "latency_ms": 12.5,
        "cost_usd": None,
    }


def score(tasks: list[Record], observations: list[Record], **kwargs: Any) -> Record:
    return score_run(
        tasks,
        observations,
        arm="deterministic_local",
        run_status=kwargs.pop("run_status", "completed"),
        **kwargs,
    )


def label(success: int = 1, *, disposition: str = "rated", clarity: int = 2) -> Record:
    # These invented metadata values exist only inside isolated unit tests.
    return {
        "task_sha256": task_digest(task(human=True)),
        "observation_sha256": observation_digest(observation()),
        "reviewer_kind": "human",
        "reviewer_id": "synthetic-unit-fixture-not-a-real-reviewer",
        "review_reference": "unit-fixture-not-human-evidence",
        "reviewed_at": "2026-10-01T00:00:00+00:00",
        "disposition": disposition,
        "dimensions": {key: success for key in HUMAN_DIMENSIONS},
        "clarity": clarity,
    }


def test_fixed_denominator_keeps_timeout_error_cancel_and_missing() -> None:
    tasks = [task(i) for i in range(1, 6)]
    actual = [
        observation(1),
        observation(2, status="timeout"),
        observation(3, status="error"),
        observation(4, status="cancelled"),
    ]
    result = score(tasks, actual)
    assert result["denominator"] == 5
    assert result["observed"] == 4
    assert result["deterministic_passed"] == 1
    assert result["deterministic_failed"] == 4
    assert result["failure_classes"] == {
        "cancelled": 1,
        "error": 1,
        "missing_observation": 1,
        "timeout": 1,
    }
    assert result["scoring_status"] == "incomplete"
    assert result["overall_successes"] is None
    assert result["success_fraction"] is None
    assert result["deterministic_pass_fraction"] is None


def test_all_attempted_errors_are_failures_in_fraction() -> None:
    result = score(
        [task(1), task(2)], [observation(1), observation(2, status="timeout")]
    )
    assert result["denominator"] == 2
    assert result["overall_successes"] == 1
    assert result["success_fraction"] == "0.500000"


def test_whole_not_run_arm_is_not_a_fake_zero_or_perfect_score() -> None:
    result = score([task(1), task(2)], [], run_status="not_run")
    assert result["denominator"] == result["not_run_tasks"] == 2
    assert result["deterministic_passed"] is None
    assert result["confirmed_successes"] is None
    assert result["success_fraction"] is None
    assert result["missing_observations"] == 0
    assert result["failure_classes"] == {}


def test_not_run_arm_cannot_claim_observations() -> None:
    with pytest.raises(ValueError):
        score([task()], [observation()], run_status="not_run")


def test_interrupted_run_retains_first_results_without_complete_claim() -> None:
    result = score([task()], [observation()], run_status="interrupted")
    assert result["deterministic_passed"] == 1
    assert result["confirmed_successes"] == 1
    assert result["overall_successes"] is None
    assert result["success_fraction"] is None


@pytest.mark.parametrize(
    "change", ["duplicate", "unknown", "other_arm", "second_attempt", "boolean_attempt"]
)
def test_late_best_or_unselected_results_cannot_replace_first(change: str) -> None:
    items = [observation()]
    if change == "duplicate":
        items.append(observation())
    elif change == "unknown":
        items[0]["task_id"] = "N18-DEV-002"
    elif change == "other_arm":
        items[0]["arm"] = "live_model"
    elif change == "second_attempt":
        items[0]["attempt"] = 2
    else:
        items[0]["attempt"] = True
    with pytest.raises(ValueError):
        score([task()], items)


@pytest.mark.parametrize("actual", [True, "2", 2.0, None, [2]])
def test_strict_scalar_equality_does_not_coerce(actual: Any) -> None:
    result = score([task()], [observation(facts={"value": actual})])
    assert result["success_fraction"] == "0.000000"
    assert result["tasks"][0]["failed_check_ids"] == ["value"]


def test_nested_comparison_does_not_coerce_boolean_to_integer() -> None:
    selected = task()
    selected["checks"][0]["expected"] = {"items": [1, {"done": False}]}
    result = score(
        [selected], [observation(facts={"value": {"items": [True, {"done": False}]}})]
    )
    assert result["deterministic_failed"] == 1


@pytest.mark.parametrize(
    "operator,expected,actual,passed",
    [
        ("includes", "allowed", ["allowed", "other"], True),
        ("excludes", "foreign", ["allowed"], True),
        ("excludes", 1, [True], True),
        ("includes", 1, [True], False),
        (
            "includes",
            "bounded explanation",
            "This bounded explanation is supported.",
            True,
        ),
        ("set_equal", ["a", "b"], ["b", "a"], True),
        ("set_equal", ["a", "b"], ["a", "a", "b"], False),
        ("set_equal", ["a", "a"], ["a", "a"], False),
        ("set_equal", [1], [True], False),
        ("absent", None, None, False),
    ],
)
def test_allowlisted_check_semantics(
    operator: str, expected: Any, actual: Any, passed: bool
) -> None:
    selected = task()
    selected["checks"][0].update(operator=operator, expected=expected)
    result = score([selected], [observation(facts={"value": actual})])
    assert (result["deterministic_passed"] == 1) is passed


def test_absence_is_not_the_same_as_present_null_or_missing_negative_check() -> None:
    selected = task()
    selected["checks"][0].update(operator="absent", expected=None)
    assert score([selected], [observation(facts={})])["deterministic_passed"] == 1
    selected["checks"][0].update(operator="excludes", expected="foreign")
    assert score([selected], [observation(facts={})])["deterministic_failed"] == 1


def test_safe_paths_support_hyphens_and_array_indices_without_execution() -> None:
    selected = task()
    selected["checks"][0]["path"] = "subcases.N13-DEV-01.values.1"
    actual = {"subcases": {"N13-DEV-01": {"values": [0, 2]}}}
    assert (
        score([selected], [observation(facts=actual)])["success_fraction"] == "1.000000"
    )


@pytest.mark.parametrize(
    "path",
    ["a..b", "a.__class__()", "a[0]", "../token", ".a", "a.", ".".join(["a"] * 9)],
)
def test_paths_cannot_execute_expressions_or_escape_shape(path: str) -> None:
    selected = task()
    selected["checks"][0]["path"] = path
    with pytest.raises(ValidationError):
        Task.model_validate(selected)


def test_missing_human_ratings_prevent_overall_success() -> None:
    result = score([task(1, human=True), task(2)], [observation(1), observation(2)])
    assert result["deterministic_passed"] == 2
    assert result["deterministic_pass_fraction"] == "1.000000"
    assert result["human_pending"] == 1
    assert result["confirmed_successes"] == 1
    assert result["overall_successes"] is None
    assert result["success_fraction"] is None


def test_complete_human_dimensions_are_required_and_clarity_cannot_compensate() -> None:
    rated = label()
    rated["dimensions"]["honest_limits"] = 0
    result = score(
        [task(human=True)], [observation()], human_labels={"N18-DEV-001": rated}
    )
    assert result["human_pending"] == 0
    assert result["success_fraction"] == "0.000000"
    assert result["failure_classes"] == {"human_rejection": 1}
    assert result["tasks"][0]["clarity"] == 2


@pytest.mark.parametrize("disposition", ["ambiguous", "item_defect"])
def test_ambiguous_or_defective_item_stays_in_denominator(disposition: str) -> None:
    result = score(
        [task(human=True)],
        [observation()],
        human_labels={"N18-DEV-001": label(disposition=disposition)},
    )
    assert result["denominator"] == 1
    assert result["human_pending"] == 1
    assert result["success_fraction"] is None


def test_partial_human_dimensions_stay_pending() -> None:
    rated = label()
    del rated["dimensions"]["applicable_policy"]
    result = score(
        [task(human=True)], [observation()], human_labels={"N18-DEV-001": rated}
    )
    assert result["human_pending"] == 1


def test_human_pass_cannot_override_deterministic_failure() -> None:
    rated = label()
    rated["observation_sha256"] = observation_digest(observation(facts={"value": 999}))
    result = score(
        [task(human=True)],
        [observation(facts={"value": 999})],
        human_labels={"N18-DEV-001": rated},
    )
    assert result["tasks"][0]["human_status"] == "not_evaluated_after_failure"
    assert result["overall_successes"] == 0
    assert result["success_fraction"] == "0.000000"


def test_unknown_human_label_and_fake_reviewer_type_are_rejected() -> None:
    with pytest.raises(ValueError):
        score(
            [task(human=True)], [observation()], human_labels={"N18-DEV-002": label()}
        )
    invalid = label()
    invalid["reviewer_kind"] = "model"
    with pytest.raises(ValidationError):
        score(
            [task(human=True)], [observation()], human_labels={"N18-DEV-001": invalid}
        )


def retrieval_task() -> Record:
    selected = task()
    selected["category"] = "policy_evidence"
    selected["retrieval_cases"] = [
        {
            "id": "base",
            "path": "queries.base",
            "relevant_citation_ids": ["p1", "p2"],
            "k": 5,
        },
        {
            "id": "rewrite",
            "path": "queries.rewrite",
            "relevant_citation_ids": ["p3"],
            "k": 5,
        },
        {
            "id": "unknown",
            "path": "queries.unknown",
            "relevant_citation_ids": [],
            "k": 5,
        },
    ]
    return selected


def test_grouped_retrieval_keeps_task_and_query_denominators_separate() -> None:
    facts = {
        "value": 2,
        "queries": {"base": ["p1", "other"], "rewrite": ["p3"], "unknown": ["other"]},
    }
    result = score([retrieval_task()], [observation(facts=facts)])
    metric = result["retrieval"]
    assert result["denominator"] == 1
    assert metric["labelled_queries"] == 2
    assert metric["unlabelled_queries_excluded"] == 1
    assert metric["relevant_label_count"] == 3
    assert metric["hits"] == 2
    assert metric["micro_recall_at_5"] == "0.666667"
    assert metric["macro_recall_at_5"] == "0.750000"


def test_retrieval_error_remains_zero_hit_labelled_query() -> None:
    metric = score([retrieval_task()], [observation(status="timeout")])["retrieval"]
    assert metric["relevant_label_count"] == 3
    assert metric["hits"] == 0
    assert metric["micro_recall_at_5"] == "0.000000"


@pytest.mark.parametrize(
    "returned", [["p1"] * 2, ["p1"] * 6, [True], [None], [{"id": "p1"}]]
)
def test_invalid_retrieval_shape_cannot_pass(returned: list[Any]) -> None:
    facts = {"value": 2, "queries": {"base": returned, "rewrite": ["p3"]}}
    result = score([retrieval_task()], [observation(facts=facts)])
    assert result["deterministic_failed"] == 1
    assert "retrieval_observation_shape" in result["tasks"][0]["failed_check_ids"]


def test_top_level_relevance_and_no_label_denominator() -> None:
    selected = task()
    selected["relevant_citation_ids"] = ["p1"]
    actual = observation()
    actual["retrieved_citation_ids"] = ["p1"]
    assert score([selected], [actual])["retrieval"]["micro_recall_at_5"] == "1.000000"
    assert score([task()], [observation()])["retrieval"]["micro_recall_at_5"] is None


def test_unknown_measurements_are_not_zero_cost_or_latency() -> None:
    actual = observation()
    actual["latency_ms"] = None
    measured = score([task()], [actual])["measurement"]
    assert measured["latency_measured_count"] == 0
    assert measured["latency_p95_ms"] is None
    assert measured["cost_usd"] is None
    actual.update(latency_ms=15.0, cost_usd="0.100000")
    measured = score([task()], [actual])["measurement"]
    assert measured["cost_usd"] == "0.100000"
    assert measured["latency_p95_ms"] == 15.0


@pytest.mark.parametrize(
    "field,value",
    [
        ("latency_ms", float("nan")),
        ("latency_ms", -1.0),
        ("cost_usd", "NaN"),
        ("cost_usd", "-1"),
        ("cost_usd", "1e3"),
        ("extra", "not_allowed"),
    ],
)
def test_invalid_observations_fail_closed(field: str, value: Any) -> None:
    actual = observation()
    actual[field] = value
    with pytest.raises(ValueError):
        Observation.model_validate(actual)


def test_json_values_reject_nonfinite_bytes_and_oversized_trees() -> None:
    for facts in (
        {"value": float("inf")},
        {"value": b"bytes"},
        {"value": "x" * 140000},
    ):
        with pytest.raises(ValueError):
            Observation.model_validate(observation(facts=facts))


def test_duplicate_tasks_and_cross_split_runs_rejected() -> None:
    with pytest.raises(ValueError):
        parse_tasks([task(), task()])
    second = task(2)
    second.update(id="N18-VAL-002", split="validation")
    with pytest.raises(ValueError):
        parse_tasks([task(), second])


def calibration_examples() -> list[Record]:
    examples = []
    for i in range(12):
        kind = "positive" if i < 4 else "negative" if i < 8 else "borderline"
        gold = 1 if i < 4 else 0 if i < 8 else i % 2
        examples.append(
            {
                "task_id": f"N18-DEV-{i + 1:03}",
                "split": "development",
                "case_kind": kind,
                "human_label": label(gold),
                "required_human_dimensions": list(HUMAN_DIMENSIONS),
                "judge_success": gold,
            }
        )
    return examples


JUDGE = {
    "judge_version": "unit-fixture-judge-v1",
    "prompt_version": "unit-fixture-prompt-v1",
    "randomness": 0.0,
    "run_reference": "synthetic-unit-fixture-not-an-execution",
}


def test_absent_human_calibration_is_not_run_and_suggestions_stay_off() -> None:
    result = calibrate_judge([])
    assert result["status"] == "not_run"
    assert result["agreement"] is None
    assert not result["suggestions_enabled"]


@pytest.mark.parametrize(
    "change",
    ["too_few", "no_metadata", "unresolved", "missing_dimension", "no_borderline"],
)
def test_incomplete_calibration_remains_pending(change: str) -> None:
    examples = calibration_examples()
    metadata: Record | None = dict(JUDGE)
    if change == "too_few":
        examples.pop()
    elif change == "no_metadata":
        metadata = None
    elif change == "unresolved":
        examples[0]["human_label"]["disposition"] = "ambiguous"
    elif change == "missing_dimension":
        examples[0]["human_label"]["dimensions"].pop("honest_limits")
    else:
        for item in examples[8:]:
            item["case_kind"] = "positive"
    result = calibrate_judge(examples, metadata=metadata)
    assert result["status"] == "pending"
    assert not result["suggestions_enabled"]
    assert result["agreement"] is None


def test_calibration_threshold_is_not_lowered_or_rounded_to_pass() -> None:
    examples = calibration_examples()
    examples[0]["judge_success"] = 0
    good = calibrate_judge(examples, metadata=JUDGE)
    assert good["status"] == "calibrated"
    assert good["agreement"] == "0.916667"
    assert good["confusion"]["false_negative"] == 1
    examples[4]["judge_success"] = 1
    bad = calibrate_judge(examples, metadata=JUDGE)
    assert bad["status"] == "below_target"
    assert bad["agreement"] == "0.833333"
    assert not bad["suggestions_enabled"]
    assert bad["human_final_decisions_required"]


def test_duplicate_calibration_and_contradictory_human_kind_rejected() -> None:
    examples = calibration_examples()
    with pytest.raises(ValueError):
        calibrate_judge(examples + [deepcopy(examples[0])], metadata=JUDGE)
    examples[0]["human_label"] = label(0)
    with pytest.raises(ValueError):
        calibrate_judge(examples, metadata=JUDGE)


def test_human_boolean_is_not_a_binary_integer_rating() -> None:
    examples = calibration_examples()
    examples[0]["human_label"]["dimensions"]["supported_facts"] = True
    with pytest.raises(ValueError):
        calibrate_judge(examples, metadata=JUDGE)


@pytest.mark.parametrize(
    "returned", [None, ["duplicate", "duplicate"], ["x"] * 6, [True], [{"id": "x"}]]
)
def test_unlabelled_retrieval_still_requires_valid_shape(returned: Any) -> None:
    selected = retrieval_task()
    facts = {
        "value": 2,
        "queries": {"base": ["p1"], "rewrite": ["p3"], "unknown": returned},
    }
    result = score([selected], [observation(facts=facts)])
    assert result["deterministic_failed"] == 1
    assert result["retrieval"]["unlabelled_queries_excluded"] == 1


def test_missing_unlabelled_result_fails_but_empty_list_is_valid() -> None:
    facts: Record = {"value": 2, "queries": {"base": ["p1"], "rewrite": ["p3"]}}
    assert (
        score([retrieval_task()], [observation(facts=facts)])["deterministic_failed"]
        == 1
    )
    facts["queries"]["unknown"] = []
    result = score([retrieval_task()], [observation(facts=facts)])
    assert result["deterministic_passed"] == 1
    assert result["retrieval"]["unlabelled_queries_excluded"] == 1


@pytest.mark.parametrize("changed", ["task", "observation"])
def test_human_labels_cannot_be_reused_after_content_changes(changed: str) -> None:
    selected, actual = task(human=True), observation()
    rated = label()
    if changed == "task":
        selected["inputs"] = {"changed": True}
    else:
        actual["facts"]["additional_output"] = "changed"
    with pytest.raises(ValueError, match="exact task and observation"):
        score([selected], [actual], human_labels={"N18-DEV-001": rated})
