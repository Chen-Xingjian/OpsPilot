"""Prepare public response reviews; supplied labels never authenticate a human."""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from evals.contracts import (
    HUMAN_DIMENSIONS,
    Observation,
    Task,
    bounded_json,
    observation_digest,
    parse_tasks,
    task_digest,
)
from evals.dataset import audit_calibration_plan
from evals.scoring import CalibrationExample, JudgeMetadata, calibrate_judge, score_run

Record = dict[str, Any]
PACKET_VERSION = "n25-human-review-packet-v1"
RUBRIC_VERSION = "n18-human-rubric-v1"
REQUIRED_SOURCES = {
    "evals/dev/tasks.json",
    "evals/calibration-plan.json",
    "evals/contracts.py",
    "evals/scoring.py",
    "backend/migrations/sql/0001_business.sql",
    "backend/migrations/sql/0002_workflow.sql",
    "backend/migrations/sql/0002_effect_integrity.sql",
}


class CalibrationInputError(ValueError):
    """Only fixed diagnostics are exposed; caller data is not an error message."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise CalibrationInputError(message)


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode()).hexdigest()


def prepare_review_packet(
    tasks: Sequence[Task | Record],
    report: Record,
    plan: Record,
    *,
    dataset_sha256: str,
    source_sha256: Mapping[str, str],
) -> Record:
    """Copy twelve actual public responses with empty review fields.

    The caller must use the verified public loader for raw file-to-task binding
    and obtain current source hashes locally. This pure function reads no files,
    calls no model and cannot authenticate runner or reviewer provenance.
    """
    try:
        return _prepare(tasks, report, plan, dataset_sha256, source_sha256)
    except (ValueError, KeyError, TypeError, RecursionError):
        raise CalibrationInputError(
            "Invalid or stale public calibration input"
        ) from None


def _prepare(
    tasks: Sequence[Task | Record],
    report: Record,
    plan: Record,
    dataset_sha256: str,
    source_sha256: Mapping[str, str],
) -> Record:
    selected = parse_tasks(tasks)
    ids = [f"N18-DEV-{i:03}" for i in range(1, 61)]
    _require([t.id for t in selected] == ids, "Expected sixty ordered public tasks")
    _require(all(t.split == "development" for t in selected), "Development only")
    bounded_json(report, maximum_bytes=2_000_000)
    bounded_json(plan)
    sources = dict(source_sha256)
    bounded_json(sources, maximum_bytes=131072)
    _require(
        set(sources) >= REQUIRED_SOURCES
        and all(
            type(key) is str
            and 0 < len(key) <= 240
            and not key.startswith("/")
            and all(part not in {"", ".", ".."} for part in key.split("/"))
            and type(value) is str
            and re.fullmatch(r"[0-9a-f]{64}", value) is not None
            for key, value in sources.items()
        ),
        "Invalid current source map",
    )
    _require(
        dataset_sha256 == "sha256:" + sources["evals/dev/tasks.json"],
        "Dataset source pin mismatch",
    )
    audit = audit_calibration_plan(plan, selected, dataset_sha256)
    frozen = report["freeze"]
    _require(
        report["node_id"] == "N18"
        and report["status"] == "completed"
        and report["source_matches_freeze"] is True
        and report["human_labels"] == "not_supplied"
        and type(report["real_model_calls"]) is int
        and report["real_model_calls"] == 0
        and report["real_customer_effects"] is False
        and report["interrupted"] is False
        and report["group_errors"] == []
        and frozen["plan_version"] == "n18-development-run-plan-v1"
        and frozen["dataset_version"] == "n18-public-development-v1"
        and frozen["selected_task_ids"] == ids
        and frozen["human_rubric_version"] == RUBRIC_VERSION
        and type(frozen["attempts_per_task"]) is int
        and frozen["attempts_per_task"] == 1
        and type(frozen["outer_retries"]) is int
        and frozen["outer_retries"] == 0
        and _canonical(frozen["source_sha256"]) == _canonical(sources),
        "Unbound or incomplete current run",
    )
    lifecycle = report["database_lifecycle"]
    expected_groups = {
        "order_facts",
        "policy_evidence",
        "tickets",
        "ticket_commit_boundaries",
        "metrics",
        "recovery",
    }
    _require(
        type(lifecycle) is list
        and len(lifecycle) == len(expected_groups)
        and all(
            type(row) is dict
            and set(row) == {"group", "created", "removed"}
            and type(row["group"]) is str
            and row["created"] is True
            and row["removed"] is True
            for row in lifecycle
        )
        and {row["group"] for row in lifecycle} == expected_groups,
        "Incomplete owned database cleanup",
    )
    observations = [Observation.model_validate(o) for o in report["observations"]]
    _require(
        len(observations) == 60
        and {o.task_id for o in observations} == set(ids)
        and all(o.arm == "deterministic_local" for o in observations),
        "Invalid first observation inventory",
    )
    score = score_run(
        selected, observations, arm="deterministic_local", run_status="completed"
    )
    _require(_canonical(score) == _canonical(report["score"]), "Altered score")
    observed = {o.task_id: o for o in observations}
    by_id = {t.id: t for t in selected}
    examples = []
    for selection in plan["selections"]:
        identifier = selection["task_id"]
        task, observation = by_id[identifier], observed[identifier]
        _require(
            task.required_human_dimensions == list(HUMAN_DIMENSIONS)
            and observation.status == "completed",
            "Review requires completed original evidence and the full rubric",
        )
        examples.append(
            {
                "task_id": identifier,
                "split": "development",
                "task_sha256": task_digest(task),
                "observation_sha256": observation_digest(observation),
                "task": task.model_dump(mode="json"),
                "observation": observation.model_dump(mode="json"),
                "required_human_dimensions": list(HUMAN_DIMENSIONS),
                "planned_teaching_purpose": selection["teaching_purpose"],
                "review_focus": selection["review_focus"],
                "actual_case_kind": None,
                "teaching_variant_prepared": False,
                "human_label": None,
                "judge_suggestion": None,
            }
        )
    packet: Record = {
        "schema_version": PACKET_VERSION,
        "node_id": "N25",
        "split": "development",
        "status": "prepared_unlabelled_original_responses",
        "dataset_sha256": dataset_sha256,
        "task_set_semantic_sha256": _hash([t.model_dump() for t in selected]),
        "source_manifest_sha256": _hash(sources),
        "source_sha256": sources,
        "run_semantic_sha256": _hash(report),
        "plan_semantic_sha256": _hash(plan),
        "human_rubric_version": RUBRIC_VERSION,
        "selected_existing_tasks": 12,
        "adds_evaluation_tasks": 0,
        "human_labels_supplied": 0,
        "judge_suggestions_supplied": 0,
        "calibration_status": "not_run",
        "agreement": None,
        "suggestions_enabled": False,
        "human_provenance_verified": False,
        "calibration_plan_audit": audit,
        "examples": examples,
        "limits": [
            "Original responses are copied; teaching purposes are not human outcomes.",
            "The caller verifies raw public files with load_bundle before this API.",
            "Hash consistency does not prove runtime or human provenance.",
            "No model call, human rating, validation or sealed evaluation occurred.",
            "Authorization, actions and hard security never depend on judge agreement.",
        ],
    }
    packet["packet_sha256"] = _hash(packet)
    return packet


def assess_calibration(
    tasks: Sequence[Task | Record],
    report: Record,
    plan: Record,
    examples: Sequence[CalibrationExample | Record],
    *,
    dataset_sha256: str,
    source_sha256: Mapping[str, str],
    metadata: JudgeMetadata | Record | None = None,
) -> Record:
    """Calculate supplied pair agreement without enabling or approving a judge."""
    packet = prepare_review_packet(
        tasks, report, plan, dataset_sha256=dataset_sha256, source_sha256=source_sha256
    )
    try:
        _require(len(examples) <= 12, "Too many supplied calibration pairs")
        supplied = [
            row
            if isinstance(row, CalibrationExample)
            else CalibrationExample.model_validate(row)
            for row in examples
        ]
        originals = {row["task_id"]: row for row in packet["examples"]}
        _require(
            len(supplied) <= 12
            and len({row.task_id for row in supplied}) == len(supplied),
            "Calibration pairs must be unique selected examples",
        )
        for row in supplied:
            original = originals[row.task_id]
            _require(
                row.split == "development"
                and row.required_human_dimensions == list(HUMAN_DIMENSIONS)
                and row.human_label.task_sha256 == original["task_sha256"]
                and row.human_label.observation_sha256
                == original["observation_sha256"],
                "Stale or mismatched label binding",
            )
        calculation = calibrate_judge(supplied, metadata=metadata)
    except (ValueError, KeyError, TypeError, RecursionError):
        raise CalibrationInputError(
            "Invalid or stale supplied calibration pairs"
        ) from None
    threshold_met = calculation.pop("suggestions_enabled")
    return {
        "schema_version": "n25-unverified-calibration-assessment-v1",
        "packet_sha256": packet["packet_sha256"],
        "selected_denominator": 12,
        "supplied_pairs": len(supplied),
        "missing_pairs": 12 - len(supplied),
        "supplied_pair_calculation": calculation,
        "supplied_agreement_threshold_met": threshold_met,
        "calibration_status": "pending_provenance_and_judge_configuration",
        "human_provenance_verified": False,
        "judge_execution_verified": False,
        "suggestions_enabled": False,
        "authorization_or_action_decision": False,
        "limits": [
            "Arithmetic uses supplied labels; identities are not authenticated.",
            "Missing and unresolved selections stay in the twelve-example inventory.",
            "The ninety-percent target does not authorize judge use or a release.",
        ],
    }
