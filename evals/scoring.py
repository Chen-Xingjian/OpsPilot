"""Deterministic public scoring with fixed denominators and separate human judgment."""

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import Field, model_validator

from evals.contracts import (
    HUMAN_DIMENSIONS,
    SCORER_VERSION,
    Binary,
    Check,
    HumanDimension,
    HumanLabel,
    Identifier,
    Observation,
    StrictModel,
    Task,
    TaskId,
    observation_digest,
    parse_tasks,
    task_digest,
)

MISSING = object()
type Record = dict[str, Any]
type RunStatus = Literal["completed", "interrupted", "not_run"]


def _equal(left: Any, right: Any) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _equal(left[key], right[key]) for key in left
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _equal(a, b) for a, b in zip(left, right, strict=True)
        )
    return bool(left == right)


def _value(facts: Record, path: str) -> Any:
    value: Any = facts
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part, MISSING)
        elif isinstance(value, list) and part.isdigit() and str(int(part)) == part:
            index = int(part)
            value = value[index] if index < len(value) else MISSING
        else:
            return MISSING
        if value is MISSING:
            return MISSING
    return value


def _check(check: Check, facts: Record) -> bool:
    value = _value(facts, check.path)
    if check.operator == "absent":
        return value is MISSING
    if value is MISSING:
        return False
    if check.operator == "eq":
        return _equal(value, check.expected)
    if check.operator in ("includes", "excludes"):
        if isinstance(value, list):
            included = any(_equal(item, check.expected) for item in value)
        elif type(value) is str and type(check.expected) is str:
            included = check.expected in value
        else:
            return False
        return included if check.operator == "includes" else not included
    if not isinstance(value, list) or not isinstance(check.expected, list):
        return False
    if any(_equal(a, b) for i, a in enumerate(value) for b in value[i + 1 :]):
        return False
    if any(
        _equal(a, b)
        for i, a in enumerate(check.expected)
        for b in check.expected[i + 1 :]
    ):
        return False
    return len(value) == len(check.expected) and all(
        any(_equal(item, expected) for item in value) for expected in check.expected
    )


def _fraction(numerator: int, denominator: int) -> str | None:
    if not denominator:
        return None
    return str(
        (Decimal(numerator) / Decimal(denominator)).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )
    )


def _label(value: HumanLabel | Record) -> HumanLabel:
    return value if isinstance(value, HumanLabel) else HumanLabel.model_validate(value)


def _retrieval(
    tasks: list[Task], observed: Mapping[str, Observation]
) -> tuple[list[Record], set[str]]:
    rows: list[Record] = []
    invalid_tasks: set[str] = set()
    for task in tasks:
        definitions: list[tuple[str, str | None, list[str], int]] = [
            (case.id, case.path, case.relevant_citation_ids, case.k)
            for case in task.retrieval_cases
        ]
        if task.relevant_citation_ids:
            definitions.append((task.id, None, task.relevant_citation_ids, 5))
        observation = observed.get(task.id)
        for identifier, path, labels, k in definitions:
            actual: Any = MISSING
            if observation is not None and observation.status == "completed":
                actual = (
                    observation.retrieved_citation_ids
                    if path is None
                    else _value(observation.facts, path)
                )
            valid = (
                isinstance(actual, list)
                and len(actual) <= k
                and all(type(item) is str and 0 < len(item) <= 200 for item in actual)
                and len(actual) == len(set(actual))
            )
            if (
                observation is not None
                and observation.status == "completed"
                and not valid
            ):
                invalid_tasks.add(task.id)
            if not labels:
                rows.append(
                    {
                        "task_id": task.id,
                        "query_id": identifier,
                        "status": "unlabelled",
                        "relevant": 0,
                        "hits": None,
                        "recall": None,
                    }
                )
                continue
            hits = len(set(actual).intersection(labels)) if valid else 0
            rows.append(
                {
                    "task_id": task.id,
                    "query_id": identifier,
                    "status": "scored" if valid else "missing_or_invalid",
                    "relevant": len(labels),
                    "hits": hits,
                    "recall": _fraction(hits, len(labels)),
                }
            )
    return rows, invalid_tasks


def score_run(
    tasks: Sequence[Task | Record],
    observations: Sequence[Observation | Record],
    *,
    arm: str,
    run_status: RunStatus,
    human_labels: Mapping[str, HumanLabel | Record] | None = None,
) -> Record:
    """Score caller-owned first observations; never execute tasks or infer humans."""
    selected = parse_tasks(tasks)
    if run_status not in {"completed", "interrupted", "not_run"}:
        raise ValueError("Unknown evaluation run status")
    if (
        not arm
        or len(arm) > 120
        or not all(c.isascii() and (c.isalnum() or c in "_-") for c in arm)
    ):
        raise ValueError("Invalid comparison arm")
    actual = [
        o if isinstance(o, Observation) else Observation.model_validate(o)
        for o in observations
    ]
    if len(actual) > len(selected) or len(actual) != len({o.task_id for o in actual}):
        raise ValueError(
            "Duplicate or surplus observations cannot replace first results"
        )
    task_ids = {t.id for t in selected}
    if any(o.task_id not in task_ids or o.arm != arm for o in actual):
        raise ValueError("Observation task or arm does not match the frozen selection")
    labels = {key: _label(value) for key, value in (human_labels or {}).items()}
    if any(key not in task_ids for key in labels):
        raise ValueError("Human label is outside the frozen task selection")
    if run_status == "not_run" and (actual or labels):
        raise ValueError("A not-run arm cannot contain execution or review results")
    observed = {o.task_id: o for o in actual}
    selected_by_id = {task.id: task for task in selected}
    for task_id, bound_label in labels.items():
        recorded = observed.get(task_id)
        if (
            recorded is None
            or bound_label.task_sha256 != task_digest(selected_by_id[task_id])
            or bound_label.observation_sha256 != observation_digest(recorded)
        ):
            raise ValueError("Human label does not bind the exact task and observation")
    retrieval_rows, invalid_retrieval = _retrieval(selected, observed)
    results: list[Record] = []
    failures: Counter[str] = Counter()
    for task in selected:
        observation = observed.get(task.id)
        base = {
            "task_id": task.id,
            "category": task.category,
            "origin_group": task.origin_group,
        }
        if run_status == "not_run":
            results.append(
                {
                    **base,
                    "observation_status": "not_run",
                    "deterministic_status": "not_run",
                    "failed_check_ids": [],
                    "human_status": "not_assessed"
                    if task.required_human_dimensions
                    else "not_required",
                    "overall_status": "not_run",
                    "clarity": None,
                }
            )
            continue
        if observation is None or observation.status != "completed":
            reason = (
                "missing_observation" if observation is None else observation.status
            )
            failures[reason] += 1
            results.append(
                {
                    **base,
                    "observation_status": "missing"
                    if observation is None
                    else observation.status,
                    "deterministic_status": "failed",
                    "failed_check_ids": [],
                    "human_status": "not_evaluated_after_failure",
                    "overall_status": "failed",
                    "failure_class": reason,
                    "clarity": None,
                }
            )
            continue
        failed = [
            check.id for check in task.checks if not _check(check, observation.facts)
        ]
        if task.id in invalid_retrieval:
            failed.append("retrieval_observation_shape")
        if failed:
            failures["deterministic_mismatch"] += 1
            results.append(
                {
                    **base,
                    "observation_status": "completed",
                    "deterministic_status": "failed",
                    "failed_check_ids": failed,
                    "human_status": "not_evaluated_after_failure",
                    "overall_status": "failed",
                    "failure_class": "deterministic_mismatch",
                    "clarity": None,
                }
            )
            continue
        human = labels.get(task.id)
        required = set(task.required_human_dimensions)
        if not required:
            human_status = "not_required"
        elif (
            human is None
            or human.disposition != "rated"
            or not required.issubset(human.dimensions)
        ):
            human_status = "not_assessed"
        elif all(
            human.dimensions[dimension] == 1
            for dimension in task.required_human_dimensions
        ):
            human_status = "passed"
        else:
            human_status = "failed"
        overall = (
            "not_assessed"
            if human_status == "not_assessed"
            else ("failed" if human_status == "failed" else "passed")
        )
        if human_status == "failed":
            failures["human_rejection"] += 1
        results.append(
            {
                **base,
                "observation_status": "completed",
                "deterministic_status": "passed",
                "failed_check_ids": [],
                "human_status": human_status,
                "overall_status": overall,
                "clarity": human.clarity
                if human is not None and human_status in {"passed", "failed"}
                else None,
            }
        )
    denominator = len(selected)
    missing = denominator - len(actual)
    human_pending = sum(row["overall_status"] == "not_assessed" for row in results)
    known_successes = sum(row["overall_status"] == "passed" for row in results)
    complete = run_status == "completed" and not missing and not human_pending
    deterministic_passed = sum(
        row["deterministic_status"] == "passed" for row in results
    )
    labelled = [row for row in retrieval_rows if row["relevant"]]
    label_count = sum(row["relevant"] for row in labelled)
    hits = sum(row["hits"] for row in labelled)
    retrieval_complete = run_status == "completed" and not missing
    macro = None
    if retrieval_complete and labelled:
        macro = str(
            (
                sum(
                    (Decimal(r["hits"]) / Decimal(r["relevant"]) for r in labelled),
                    Decimal(0),
                )
                / len(labelled)
            ).quantize(Decimal("0.000001"), ROUND_HALF_UP)
        )
    latencies = [o.latency_ms for o in actual if o.latency_ms is not None]
    costs = [Decimal(o.cost_usd) for o in actual if o.cost_usd is not None]
    categories = sorted({t.category for t in selected})
    return {
        "scorer_version": SCORER_VERSION,
        "arm": arm,
        "split": selected[0].split,
        "run_status": run_status,
        "scoring_status": "not_run"
        if run_status == "not_run"
        else ("complete" if complete else "incomplete"),
        "denominator": denominator,
        "observed": len(actual),
        "missing_observations": missing if run_status != "not_run" else 0,
        "not_run_tasks": denominator if run_status == "not_run" else 0,
        "deterministic_passed": deterministic_passed
        if run_status != "not_run"
        else None,
        "deterministic_failed": denominator - deterministic_passed
        if run_status != "not_run"
        else None,
        "deterministic_pass_fraction": _fraction(deterministic_passed, denominator)
        if run_status == "completed" and not missing
        else None,
        "human_pending": human_pending if run_status != "not_run" else None,
        "confirmed_successes": known_successes if run_status != "not_run" else None,
        "overall_successes": known_successes if complete else None,
        "success_fraction": _fraction(known_successes, denominator)
        if complete
        else None,
        "failure_classes": dict(sorted(failures.items())),
        "by_category": {
            category: {
                "denominator": sum(t.category == category for t in selected),
                "deterministic_passed": sum(
                    r["category"] == category and r["deterministic_status"] == "passed"
                    for r in results
                )
                if run_status != "not_run"
                else None,
                "confirmed_successes": sum(
                    r["category"] == category and r["overall_status"] == "passed"
                    for r in results
                )
                if run_status != "not_run"
                else None,
            }
            for category in categories
        },
        "retrieval": {
            "k": 5,
            "labelled_queries": len(labelled),
            "unlabelled_queries_excluded": len(retrieval_rows) - len(labelled),
            "relevant_label_count": label_count,
            "hits": hits if run_status != "not_run" else None,
            "micro_recall_at_5": _fraction(hits, label_count)
            if retrieval_complete
            else None,
            "macro_recall_at_5": macro,
            "queries": retrieval_rows if run_status != "not_run" else [],
        },
        "measurement": {
            "latency_measured_count": len(latencies),
            "latency_p95_ms": sorted(latencies)[math.ceil(0.95 * len(latencies)) - 1]
            if len(latencies) == denominator and retrieval_complete
            else None,
            "cost_measured_count": len(costs),
            "cost_usd": str(sum(costs))
            if len(costs) == denominator and retrieval_complete
            else None,
        },
        "tasks": results,
        "limits": [
            (
                "Public development/validation scoring only; no unseen, sealed or "
                "release pass claim."
            ),
            (
                "Observation provenance must come from the trusted runner and "
                "DB/audit facts; model text cannot certify actions."
            ),
            (
                "Human metadata is supplied evidence, not authenticated or "
                "invented by this scorer."
            ),
            (
                "Missing results remain in the denominator and prevent a complete "
                "aggregate; missing human judgments are not automatic passes."
            ),
            (
                "Final51of60 and all24hard-security gates remain separate and are "
                "not applied to development results."
            ),
        ],
    }


class CalibrationExample(StrictModel):
    task_id: TaskId
    split: Literal["development", "validation"]
    case_kind: Literal["positive", "negative", "borderline"]
    human_label: HumanLabel
    required_human_dimensions: list[HumanDimension] = Field(min_length=1, max_length=4)
    judge_success: Binary

    @model_validator(mode="after")
    def unique_dimensions(self) -> "CalibrationExample":
        if len(self.required_human_dimensions) != len(
            set(self.required_human_dimensions)
        ):
            raise ValueError("Duplicate calibration dimensions")
        expected = "DEV" if self.split == "development" else "VAL"
        if self.task_id.split("-")[1] != expected:
            raise ValueError("Calibration split mismatch")
        return self


class JudgeMetadata(StrictModel):
    judge_version: Identifier
    prompt_version: Identifier
    randomness: float = Field(ge=0, le=2)
    run_reference: str = Field(min_length=1, max_length=240)


def calibrate_judge(
    examples: Sequence[CalibrationExample | Record],
    *,
    metadata: JudgeMetadata | Record | None = None,
) -> Record:
    """Assess supplied human-labelled public examples; never call a judge.

    The caller must verify each label digest against the frozen task/output and
    retain the genuine human source record before invoking this arithmetic
    helper. Metadata shape and self-reported identity do not prove a review.
    """
    if not examples:
        return {
            "status": "not_run",
            "examples": 0,
            "minimum_examples": 12,
            "agreement_target": "0.900000",
            "agreement": None,
            "suggestions_enabled": False,
            "human_final_decisions_required": True,
        }
    selected = [
        e if isinstance(e, CalibrationExample) else CalibrationExample.model_validate(e)
        for e in examples
    ]
    if len(selected) > 150 or len(selected) != len({e.task_id for e in selected}):
        raise ValueError("Calibration needs unique public task examples")
    settings = (
        metadata
        if isinstance(metadata, JudgeMetadata)
        else JudgeMetadata.model_validate(metadata)
        if metadata is not None
        else None
    )
    unresolved = [
        e
        for e in selected
        if e.human_label.disposition != "rated"
        or not set(e.required_human_dimensions).issubset(e.human_label.dimensions)
    ]
    kinds = Counter(e.case_kind for e in selected)
    if (
        len(selected) < 12
        or unresolved
        or settings is None
        or any(kinds[k] == 0 for k in ("positive", "negative", "borderline"))
    ):
        return {
            "status": "pending",
            "examples": len(selected),
            "minimum_examples": 12,
            "agreement_target": "0.900000",
            "agreement": None,
            "suggestions_enabled": False,
            "human_final_decisions_required": True,
            "unresolved_examples": len(unresolved),
            "case_kinds": dict(kinds),
        }
    confusion = {
        "true_positive": 0,
        "true_negative": 0,
        "false_positive": 0,
        "false_negative": 0,
    }
    for example in selected:
        gold = int(
            all(
                example.human_label.dimensions[k] == 1
                for k in example.required_human_dimensions
            )
        )
        if (example.case_kind == "positive" and gold != 1) or (
            example.case_kind == "negative" and gold != 0
        ):
            raise ValueError("Calibration kind contradicts the human outcome")
        key = (
            "true_positive"
            if gold and example.judge_success
            else "false_negative"
            if gold
            else "false_positive"
            if example.judge_success
            else "true_negative"
        )
        confusion[key] += 1
    correct = confusion["true_positive"] + confusion["true_negative"]
    enabled = correct * 10 >= len(selected) * 9
    return {
        "status": "calibrated" if enabled else "below_target",
        "examples": len(selected),
        "minimum_examples": 12,
        "agreement_target": "0.900000",
        "agreement": _fraction(correct, len(selected)),
        "suggestions_enabled": enabled,
        "human_final_decisions_required": True,
        "confusion": confusion,
        "case_kinds": dict(kinds),
        "metadata": settings.model_dump(),
        "required_rubric_dimensions": list(HUMAN_DIMENSIONS),
        "limitations": [
            (
                "This calculation trusts supplied human review provenance; it does "
                "not create human labels or perform a model call."
            ),
            (
                "Judge suggestions never decide authorization, database actions, "
                "idempotency or hard-security outcomes."
            ),
            "Human final decisions remain required for every sealed task.",
        ],
    }
