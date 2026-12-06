"""Invented unit fixtures only: no runtime observation, human or judge evidence."""

from copy import deepcopy
from typing import Any

import pytest
from evals.calibration import (
    REQUIRED_SOURCES,
    CalibrationInputError,
    assess_calibration,
    prepare_review_packet,
)
from evals.contracts import HUMAN_DIMENSIONS, task_digest
from evals.scoring import score_run

Record = dict[str, Any]
DATASET = "sha256:" + "a" * 64


def inputs() -> tuple[list[Record], Record, Record, dict[str, str]]:
    tasks = [
        {
            "id": f"N18-DEV-{i:03}",
            "split": "development",
            "category": "order_facts",
            "origin_group": "synthetic-unit-origin",
            "scenario_id": "synthetic_unit_only",
            "provenance": {
                "source_ids": ["synthetic-unit-source"],
                "entity_ids": [],
                "template_ids": ["synthetic-unit-template"],
                "derived_from": [],
            },
            "inputs": {},
            "checks": [
                {"id": "value", "path": "value", "operator": "eq", "expected": 2}
            ],
            "required_human_dimensions": list(HUMAN_DIMENSIONS) if i <= 12 else [],
        }
        for i in range(1, 61)
    ]
    observations = [
        {
            "task_id": t["id"],
            "arm": "deterministic_local",
            "attempt": 1,
            "status": "completed",
            "facts": {"value": 2, "answer_text": "Synthetic unit response only."},
        }
        for t in tasks
    ]
    sources = {key: "b" * 64 for key in REQUIRED_SOURCES}
    sources["evals/dev/tasks.json"] = "a" * 64
    report = {
        "node_id": "N18",
        "status": "completed",
        "source_matches_freeze": True,
        "human_labels": "not_supplied",
        "real_model_calls": 0,
        "real_customer_effects": False,
        "interrupted": False,
        "group_errors": [],
        "database_lifecycle": [
            {"group": group, "created": True, "removed": True}
            for group in (
                "order_facts",
                "policy_evidence",
                "tickets",
                "ticket_commit_boundaries",
                "metrics",
                "recovery",
            )
        ],
        "freeze": {
            "plan_version": "n18-development-run-plan-v1",
            "dataset_version": "n18-public-development-v1",
            "selected_task_ids": [t["id"] for t in tasks],
            "human_rubric_version": "n18-human-rubric-v1",
            "attempts_per_task": 1,
            "outer_retries": 0,
            "source_sha256": deepcopy(sources),
        },
        "observations": observations,
        "score": score_run(
            tasks, observations, arm="deterministic_local", run_status="completed"
        ),
    }
    plan = {
        "schema_version": "n18-calibration-plan-v1",
        "status": "pending_human_calibration",
        "development_dataset_sha256": DATASET,
        "selected_count": 12,
        "adds_evaluation_tasks": 0,
        "calibration_executed": False,
        "agreement": None,
        "suggestions_enabled": False,
        "judge_metadata": None,
        "instructions": ["Synthetic unit fixture; not real calibration evidence."],
        "selections": [
            {
                "task_id": task["id"],
                "split": "development",
                "task_sha256": task_digest(task),
                "teaching_purpose": ("positive", "negative", "borderline")[i % 3],
                "expected_response_variant_instruction": "Synthetic planned copy only.",
                "review_focus": "Synthetic unit focus only.",
                "required_human_dimensions": list(HUMAN_DIMENSIONS),
                "variant_response": None,
                "observation_sha256": None,
                "human_label": None,
                "judge_suggestion": None,
            }
            for i, task in enumerate(tasks[:12])
        ],
    }
    return tasks, report, plan, sources


def prepare(values: tuple[list[Record], Record, Record, dict[str, str]]) -> Record:
    tasks, report, plan, sources = values
    return prepare_review_packet(
        tasks, report, plan, dataset_sha256=DATASET, source_sha256=sources
    )


def pairs(packet: Record) -> list[Record]:
    rows = []
    for i, example in enumerate(packet["examples"]):
        # The example metadata and ratings below are deliberately invented tests.
        success = int(i < 6)
        rows.append(
            {
                "task_id": example["task_id"],
                "split": "development",
                "case_kind": "positive"
                if i < 4
                else "negative"
                if i >= 8
                else "borderline",
                "required_human_dimensions": list(HUMAN_DIMENSIONS),
                "human_label": {
                    "task_sha256": example["task_sha256"],
                    "observation_sha256": example["observation_sha256"],
                    "reviewer_kind": "human",
                    "reviewer_id": "synthetic-unit-only-not-human-evidence",
                    "review_reference": "synthetic-unit-only",
                    "reviewed_at": "2026-10-01T00:00:00+00:00",
                    "disposition": "rated",
                    "dimensions": dict.fromkeys(HUMAN_DIMENSIONS, success),
                    "clarity": None,
                },
                "judge_success": success,
            }
        )
    return rows


def assess(
    values: tuple[list[Record], Record, Record, dict[str, str]], rows: list[Record]
) -> Record:
    tasks, report, plan, sources = values
    return assess_calibration(
        tasks,
        report,
        plan,
        rows,
        dataset_sha256=DATASET,
        source_sha256=sources,
        metadata={
            "judge_version": "synthetic-unit-no-model",
            "prompt_version": "synthetic-unit-no-prompt",
            "randomness": 0.0,
            "run_reference": "synthetic-unit-not-an-execution",
        },
    )


def test_twelve_original_copies_preserve_pending_labels_and_inputs() -> None:
    values = inputs()
    before = deepcopy(values)
    packet = prepare(values)
    assert values == before
    assert len(packet["examples"]) == packet["selected_existing_tasks"] == 12
    assert packet["adds_evaluation_tasks"] == 0
    assert packet["calibration_status"] == "not_run"
    assert packet["agreement"] is None
    assert packet["suggestions_enabled"] is False
    assert packet["human_provenance_verified"] is False
    for row in packet["examples"]:
        assert (
            row["observation"]["facts"]["answer_text"]
            == "Synthetic unit response only."
        )
        assert (
            row["human_label"]
            is row["judge_suggestion"]
            is row["actual_case_kind"]
            is None
        )
        assert row["teaching_variant_prepared"] is False
    packet["examples"][0]["observation"]["facts"]["value"] = 99
    assert values == before
    assert prepare(values)["packet_sha256"] == prepare(values)["packet_sha256"]


@pytest.mark.parametrize(
    "fault",
    [
        "source",
        "dataset",
        "rubric",
        "score",
        "missing",
        "duplicate",
        "retry",
        "arm",
        "labels",
        "nonfinite",
        "sql",
        "plan_task",
        "task",
        "validation",
        "plan_label",
    ],
)
def test_reject_stale_incomplete_or_invented_inputs(fault: str) -> None:
    values = inputs()
    tasks, report, plan, sources = values
    if fault == "source":
        report["freeze"]["source_sha256"]["evals/scoring.py"] = "c" * 64
    elif fault == "dataset":
        sources["evals/dev/tasks.json"] = "c" * 64
        report["freeze"]["source_sha256"] = sources
    elif fault == "rubric":
        report["freeze"]["human_rubric_version"] = "different-rubric"
    elif fault == "score":
        report["score"]["overall_successes"] = 60
    elif fault == "missing":
        report["observations"].pop()
    elif fault == "duplicate":
        report["observations"][-1] = deepcopy(report["observations"][0])
    elif fault == "retry":
        report["observations"][0]["attempt"] = 2
    elif fault == "arm":
        report["observations"][0]["arm"] = "live_model"
    elif fault == "labels":
        report["human_labels"] = "invented"
    elif fault == "nonfinite":
        report["unknown"] = float("nan")
    elif fault == "sql":
        sources.pop("backend/migrations/sql/0001_business.sql")
        report["freeze"]["source_sha256"] = sources
    elif fault == "plan_task":
        plan["selections"][0]["task_sha256"] = "sha256:" + "c" * 64
    elif fault == "task":
        tasks[0]["checks"][0]["expected"] = 9
    elif fault == "validation":
        tasks[0]["id"] = "N18-VAL-001"
        tasks[0]["split"] = "validation"
    else:
        plan["selections"][0]["human_label"] = {"invented": True}
    with pytest.raises(CalibrationInputError):
        prepare(values)


def test_selected_runtime_error_does_not_create_a_fake_review_response() -> None:
    values = inputs()
    tasks, report, _, _ = values
    report["observations"][0]["status"] = "error"
    report["score"] = score_run(
        tasks, report["observations"], arm="deterministic_local", run_status="completed"
    )
    with pytest.raises(CalibrationInputError):
        prepare(values)


def test_empty_and_partial_pairs_keep_twelve_slots_and_no_agreement() -> None:
    values = inputs()
    selected = pairs(prepare(values))
    for provided in [[], selected[:11]]:
        result = assess(values, provided)
        assert result["selected_denominator"] == 12
        assert result["missing_pairs"] == 12 - len(provided)
        assert result["supplied_pair_calculation"]["agreement"] is None
        assert result["suggestions_enabled"] is False


def test_independent_confusion_arithmetic_does_not_authorize_a_judge() -> None:
    values = inputs()
    selected = pairs(prepare(values))
    selected[0]["judge_success"] = 0
    selected[11]["judge_success"] = 1
    result = assess(values, selected)
    calculation = result["supplied_pair_calculation"]
    assert calculation["confusion"] == {
        "true_positive": 5,
        "true_negative": 5,
        "false_positive": 1,
        "false_negative": 1,
    }
    assert calculation["agreement"] == "0.833333"
    assert result["supplied_agreement_threshold_met"] is False
    perfect = assess(values, pairs(prepare(values)))
    assert perfect["supplied_pair_calculation"]["agreement"] == "1.000000"
    assert perfect["supplied_agreement_threshold_met"] is True
    assert perfect["suggestions_enabled"] is False
    assert perfect["human_provenance_verified"] is False
    assert perfect["judge_execution_verified"] is False
    assert perfect["calibration_status"] == "pending_provenance_and_judge_configuration"


@pytest.mark.parametrize(
    "fault",
    [
        "task_hash",
        "observation_hash",
        "rubric",
        "duplicate",
        "outside",
        "boolean",
        "unresolved",
    ],
)
def test_supplied_pairs_cannot_silently_drop_or_rebind_cases(fault: str) -> None:
    values = inputs()
    selected = pairs(prepare(values))
    if fault == "task_hash":
        selected[0]["human_label"]["task_sha256"] = "sha256:" + "d" * 64
    elif fault == "observation_hash":
        selected[0]["human_label"]["observation_sha256"] = "sha256:" + "d" * 64
    elif fault == "rubric":
        selected[0]["required_human_dimensions"] = ["supported_facts"]
    elif fault == "duplicate":
        selected[-1] = deepcopy(selected[0])
    elif fault == "outside":
        selected[-1]["task_id"] = "N18-DEV-060"
    elif fault == "boolean":
        selected[0]["judge_success"] = True
    else:
        selected[0]["human_label"]["disposition"] = "ambiguous"
        result = assess(values, selected)
        assert result["supplied_pairs"] == 12
        assert result["supplied_pair_calculation"]["unresolved_examples"] == 1
        assert result["supplied_pair_calculation"]["agreement"] is None
        assert result["suggestions_enabled"] is False
        return
    with pytest.raises(CalibrationInputError):
        assess(values, selected)


def test_source_inventory_is_bounded_before_packet_copy() -> None:
    values = inputs()
    _, report, _, sources = values
    sources.update({f"synthetic/{i:05}" + "x" * 200: "a" * 64 for i in range(1000)})
    report["freeze"]["source_sha256"] = sources
    with pytest.raises(CalibrationInputError):
        prepare(values)


def test_surplus_pair_is_rejected_before_partial_selection() -> None:
    values = inputs()
    supplied = pairs(prepare(values))
    supplied.append(deepcopy(supplied[0]))
    with pytest.raises(CalibrationInputError):
        assess(values, supplied)


@pytest.mark.parametrize(
    "fault",
    ["empty", "missing", "duplicate", "not_created", "not_removed", "integer", "error"],
)
def test_cleanup_cannot_pass_vacuously_or_hide_owned_resource_failure(
    fault: str,
) -> None:
    values = inputs()
    lifecycle = values[1]["database_lifecycle"]
    if fault == "empty":
        lifecycle.clear()
    elif fault == "missing":
        lifecycle.pop()
    elif fault == "duplicate":
        lifecycle[-1] = deepcopy(lifecycle[0])
    elif fault == "not_created":
        lifecycle[0]["created"] = False
    elif fault == "not_removed":
        lifecycle[0]["removed"] = False
    elif fault == "integer":
        lifecycle[0]["removed"] = 1
    else:
        lifecycle[0]["cleanup_error_class"] = "SyntheticCleanupError"
    with pytest.raises(CalibrationInputError):
        prepare(values)
