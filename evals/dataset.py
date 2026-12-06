"""Load only fixed public evaluation inputs and audit complete origin closure."""

import argparse
import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from evals.contracts import (
    HUMAN_DIMENSIONS,
    TASK_SCHEMA_VERSION,
    Task,
    parse_tasks,
    task_digest,
)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_SCHEMA = "n18-evaluation-manifest-v1"
ORIGIN = "n05-public-synthetic-policy"
DEV_COUNTS = {
    "order_facts": 18,
    "policy_evidence": 12,
    "tickets": 12,
    "metrics": 12,
    "recovery": 6,
}
SOURCE_PATHS = {
    "n05-manifest": "data/processed/n05/manifest.json",
    "n05-orders": "data/processed/n05/orders.jsonl",
    "n05-policies": "data/processed/n05/policies.jsonl",
    "n05-hand-metric": "tests/fixtures/n05/metric-hand-oracle.json",
    "n13-retrieval-dev": "evals/retrieval/n13-dev-v1.json",
    "n14-answer-dev": "evals/answers/n14-dev-v1.json",
    "n09-authorization-contract": "backend/app/authz/service.py",
    "n15-recovery-lab": "backend/app/agent/lab.py",
    "n16-ticket-contract": "backend/app/tickets/service.py",
    "n16-ticket-lab": "backend/app/tickets/lab.py",
    "n17-independent-oracle": "tests/data/n17_oracle.py",
    "n17-analytics-contract": "backend/app/analytics/contracts.py",
}


class DatasetUnavailable(ValueError):
    """An actual public task set or its approved lineage is not available."""


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(items) != len(result):
        raise DatasetUnavailable("Duplicate JSON properties are not permitted")
    return result


def _read(root: Path, relative: str) -> bytes:
    file = root / relative
    if file.is_symlink() or file.resolve() != root.resolve() / relative:
        raise DatasetUnavailable("Public input must be a regular in-project file")
    if not file.is_file() or file.stat().st_size > 8_000_000:
        raise DatasetUnavailable("Public input is missing or exceeds its bound")
    return file.read_bytes()


def _nonfinite(value: str) -> None:
    raise DatasetUnavailable("Nonfinite JSON is not permitted")


def _json(raw: bytes) -> dict[str, Any]:
    value = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_nonfinite)
    if not isinstance(value, dict):
        raise DatasetUnavailable("Public input must contain one JSON object")
    return value


def _canonical(value: str, aliases: dict[str, str]) -> str:
    visited: set[str] = set()
    while value in aliases:
        if value in visited or len(visited) >= 100:
            raise DatasetUnavailable("Origin aliases contain a cycle")
        visited.add(value)
        value = aliases[value]
    return value


def audit_origin_groups(tasks: list[Task], manifest: dict[str, Any]) -> dict[str, Any]:
    """Union shared source/entity/template/parent exposures, not just row names."""
    aliases, origins = manifest["aliases"], manifest["origins"]
    sources, derivations = manifest["sources"], manifest["derivation_origins"]
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in aliases.items()):
        raise DatasetUnavailable("Origin aliases must be string mappings")
    for alias in aliases:
        if _canonical(alias, aliases) not in origins:
            raise DatasetUnavailable("Origin alias lacks a declared root")
    tasks_by_id = {task.id: task for task in tasks}
    if len(tasks_by_id) != len(tasks):
        raise DatasetUnavailable("Duplicate task identifiers are not permitted")
    seen: dict[tuple[str, str], tuple[str, str]] = {}
    groups: dict[str, str] = {}
    for task in tasks:
        group = _canonical(task.origin_group, aliases)
        if group not in origins or origins[group]["split"] != task.split:
            raise DatasetUnavailable("Task origin and declared split disagree")
        if group in groups and groups[group] != task.split:
            raise DatasetUnavailable("An origin group crosses splits")
        groups[group] = task.split
        exposure: list[tuple[str, str]] = [("origin", group)]
        for source_id in task.provenance.source_ids:
            if source_id not in sources:
                raise DatasetUnavailable("Task source is not declared")
            source = sources[source_id]
            if (
                _canonical(source["origin_group"], aliases) != group
                or source["split"] != task.split
            ):
                raise DatasetUnavailable("Related public sources cannot change split")
            exposure.extend(
                [("source", source_id), ("source_fingerprint", source["sha256"])]
            )
        for kind, values in (
            ("entity", task.provenance.entity_ids),
            ("template", task.provenance.template_ids),
            ("parent", task.provenance.derived_from),
        ):
            if len(set(values)) != len(values):
                raise DatasetUnavailable(
                    "Repeated provenance identifiers are ambiguous"
                )
            exposure.extend((kind, value) for value in values)
        for parent in task.provenance.derived_from:
            if parent in tasks_by_id:
                related = tasks_by_id[parent]
                parent_origin = related.origin_group
                if related.split != task.split:
                    raise DatasetUnavailable(
                        "Related task variants cannot cross splits"
                    )
            elif parent in derivations:
                parent_origin = derivations[parent]
            else:
                raise DatasetUnavailable("Task parent origin is not declared")
            if _canonical(parent_origin, aliases) != group:
                raise DatasetUnavailable("Task parent belongs to a different origin")
        for token in exposure:
            previous = seen.get(token)
            if previous is not None and previous != (group, task.split):
                raise DatasetUnavailable(
                    "Shared source, entity, template or parent leaks"
                )
            seen[token] = (group, task.split)
    return {
        "status": "verified_available_public_origins_only",
        "actual_public_tasks": len(tasks),
        "actual_origin_groups": len(groups),
        "actual_cross_split_overlaps": 0,
        "exposure_tokens_checked": len(seen),
        "full_150_split_audit": "not_verifiable_until_all_independent_splits_exist",
        "unseen_claim": False,
    }


def audit_public(
    manifest: dict[str, Any], values: Sequence[Task | dict[str, Any]]
) -> dict[str, Any]:
    """Verify current partial preparation without fabricating missing task sets."""
    fields = {
        "schema_version",
        "dataset_version",
        "allocation_version",
        "origin_rules_version",
        "scorer_version",
        "planned_total",
        "planned_counts",
        "available_public_counts",
        "strata",
        "public_files",
        "validation",
        "sealed",
        "origins",
        "aliases",
        "sources",
        "legacy_mapping",
        "task_summaries",
        "readiness",
        "label_provenance",
        "derivation_origins",
    }
    if set(manifest) != fields:
        raise DatasetUnavailable(
            "The public manifest may contain only declared metadata"
        )
    for key, allowed in {
        "sealed": {
            "status",
            "planned_tasks",
            "held_task_count",
            "held_content_sha256",
            "custodian_identity",
            "access_denial_evidence",
            "questions_or_gold_in_workspace",
            "reason",
        },
        "validation": {"status", "available_tasks", "source_review", "reason"},
        "public_files": {"development", "validation"},
    }.items():
        if not isinstance(manifest[key], dict) or set(manifest[key]) != allowed:
            raise DatasetUnavailable(
                "Reserved task records may contain only declared metadata"
            )
    for value in [
        manifest["planned_total"],
        *manifest["planned_counts"].values(),
        *manifest["available_public_counts"].values(),
        manifest["validation"]["available_tasks"],
        manifest["sealed"]["planned_tasks"],
    ]:
        if type(value) is not int:
            raise DatasetUnavailable(
                "Task counts must be integers, not flags or estimates"
            )
    if manifest.get("schema_version") != MANIFEST_SCHEMA:
        raise DatasetUnavailable("Unknown evaluation manifest version")
    if manifest.get("planned_total") != 150 or manifest.get("planned_counts") != {
        "development": 60,
        "validation": 30,
        "sealed": 60,
    }:
        raise DatasetUnavailable("The original evaluation allocation must remain150")
    if manifest.get("available_public_counts") != {"development": 60, "validation": 0}:
        raise DatasetUnavailable("Prepared and reserved task counts must stay separate")
    tasks = parse_tasks(list(values))
    if len(tasks) != 60 or Counter(task.category for task in tasks) != DEV_COUNTS:
        raise DatasetUnavailable(
            "The60prepared development tasks must match all strata"
        )
    if [task.id for task in tasks] != [f"N18-DEV-{i:03d}" for i in range(1, 61)]:
        raise DatasetUnavailable("The frozen development inventory cannot omit tasks")
    for category, count in DEV_COUNTS.items():
        if manifest["strata"].get(category) != {
            "development": count,
            "validation": count // 2,
            "sealed": count,
        }:
            raise DatasetUnavailable("Category allocation differs from the baseline")
    validation, sealed, readiness = (
        manifest["validation"],
        manifest["sealed"],
        manifest["readiness"],
    )
    if (
        manifest["public_files"]["validation"] is not None
        or validation["status"] != "reserved_unprepared"
        or validation["available_tasks"] != 0
        or validation["source_review"] is not None
        or sealed["status"] != "reserved_unprepared"
        or sealed["planned_tasks"] != 60
        or any(
            sealed[key] is not None
            for key in (
                "held_task_count",
                "held_content_sha256",
                "custodian_identity",
                "access_denial_evidence",
            )
        )
        or sealed["questions_or_gold_in_workspace"] is not False
        or readiness
        != {
            "development_prepared": True,
            "validation_prepared": False,
            "sealed_custody_verified": False,
            "complete_150_ready": False,
            "global_overlap_result": "not_verifiable_until_other_splits_exist",
        }
    ):
        raise DatasetUnavailable(
            "Missing preparation or custody cannot be represented as verified"
        )
    if set(manifest["sources"]) != set(SOURCE_PATHS):
        raise DatasetUnavailable("Public source inventory has changed")
    for alias in ("n05-syn-policy-a-01", "n05-syn-policy-b-01"):
        if _canonical(alias, manifest["aliases"]) != ORIGIN:
            raise DatasetUnavailable(
                "Legacy answer origins must remain development-exposed"
            )
    for source_id, relative in SOURCE_PATHS.items():
        source = manifest["sources"][source_id]
        if set(source) != {"path", "sha256", "origin_group", "split", "exposure"}:
            raise DatasetUnavailable("Source records require exact provenance fields")
        if source["path"] != relative or source["origin_group"] != ORIGIN:
            raise DatasetUnavailable(
                "Known public sources cannot be renamed into holdout"
            )
    expected_legacy = {
        "retrieval_file": "n13-retrieval-dev",
        "base_case_count": 12,
        "derived_case_count": 4,
        "formal_task_slots": 12,
        "answer_file": "n14-answer-dev",
        "answer_case_count": 16,
        "formal_answer_slots": 16,
        "prior_evidence_unchanged": True,
    }
    if manifest["legacy_mapping"] != expected_legacy:
        raise DatasetUnavailable(
            "Prior development examples cannot be silently dropped"
        )
    for number, task in enumerate(tasks[:16], 1):
        case_id = f"N14-DEV-{number:02d}"
        if (
            task.scenario_id != "answer_case"
            or task.inputs != {"case_id": case_id}
            or case_id not in task.provenance.derived_from
        ):
            raise DatasetUnavailable(
                "Every legacy answer case retains its development slot"
            )
    for number, task in enumerate(tasks[18:30], 1):
        expected_ids = [f"N10-DEV-{number:02d}"]
        if number in {1, 4, 7, 8}:
            expected_ids.append(f"N13-PARA-{number:02d}")
        if (
            task.scenario_id != "retrieval_group"
            or task.inputs != {"case_ids": expected_ids}
            or [case.id for case in task.retrieval_cases] != expected_ids
            or task.provenance.derived_from != expected_ids
        ):
            raise DatasetUnavailable(
                "Legacy paraphrases stay attached to their parent task"
            )
    summaries = [
        {"id": task.id, "category": task.category, "origin_group": task.origin_group}
        for task in tasks
    ]
    if manifest["task_summaries"] != summaries:
        raise DatasetUnavailable(
            "Public manifest task summaries do not match actual tasks"
        )
    audit = audit_origin_groups(tasks, manifest)
    audit.update(
        development_count=60,
        validation_available_count=0,
        sealed_held_count=None,
        complete_150_ready=False,
        generation_quality="pending_human_labels",
    )
    return audit


def load_bundle() -> tuple[dict[str, Any], list[Task], dict[str, Any]]:
    """Read fixed public files only; no sealed selector or arbitrary input path."""
    manifest = _json(_read(ROOT, "evals/manifest.json"))
    raw = _read(ROOT, "evals/dev/tasks.json")
    envelope = _json(raw)
    if (
        set(envelope) != {"schema_version", "tasks"}
        or envelope["schema_version"] != TASK_SCHEMA_VERSION
    ):
        raise DatasetUnavailable("Unknown public task envelope")
    if not isinstance(envelope["tasks"], list):
        raise DatasetUnavailable("Public tasks must be a list")
    audit = audit_public(manifest, envelope["tasks"])
    public = manifest["public_files"]["development"]
    if public != {
        "path": "evals/dev/tasks.json",
        "sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "count": 60,
    }:
        raise DatasetUnavailable("Public task bytes do not match the frozen manifest")
    for source_id, relative in SOURCE_PATHS.items():
        actual = "sha256:" + hashlib.sha256(_read(ROOT, relative)).hexdigest()
        if manifest["sources"][source_id]["sha256"] != actual:
            raise DatasetUnavailable(
                "Public source bytes do not match their declared version"
            )
    audit["source_files_verified"] = len(SOURCE_PATHS)
    return manifest, parse_tasks(envelope["tasks"]), audit


def load_public(split: str = "development") -> list[Task]:
    if split != "development":
        raise DatasetUnavailable("Only the prepared development split is available")
    return load_bundle()[1]


def audit_calibration_plan(
    plan: dict[str, Any], tasks: Sequence[Task], dataset_sha256: str
) -> dict[str, Any]:
    """Validate an unlabelled teaching worksheet without treating it as a run."""
    fixed = {
        "schema_version": "n18-calibration-plan-v1",
        "status": "pending_human_calibration",
        "development_dataset_sha256": dataset_sha256,
        "selected_count": 12,
        "adds_evaluation_tasks": 0,
        "calibration_executed": False,
        "agreement": None,
        "suggestions_enabled": False,
        "judge_metadata": None,
    }
    if set(plan) != set(fixed) | {"instructions", "selections"}:
        raise DatasetUnavailable("Unknown calibration worksheet fields")
    if any(
        plan[key] != value or type(plan[key]) is not type(value)
        for key, value in fixed.items()
    ):
        raise DatasetUnavailable("Worksheet is not an unlabelled frozen plan")
    instructions = plan["instructions"]
    if (
        not isinstance(instructions, list)
        or not instructions
        or any(not isinstance(v, str) or not v.strip() for v in instructions)
    ):
        raise DatasetUnavailable("Calibration instructions are missing")
    selections = plan["selections"]
    if not isinstance(selections, list) or len(selections) != 12:
        raise DatasetUnavailable("Calibration needs twelve existing task selections")
    by_id = {task.id: task for task in tasks}
    selected: set[str] = set()
    kinds: Counter[str] = Counter()
    keys = {
        "task_id",
        "split",
        "task_sha256",
        "teaching_purpose",
        "expected_response_variant_instruction",
        "review_focus",
        "required_human_dimensions",
        "variant_response",
        "observation_sha256",
        "human_label",
        "judge_suggestion",
    }
    for row in selections:
        if not isinstance(row, dict) or set(row) != keys:
            raise DatasetUnavailable("Unknown calibration selection fields")
        task_id = row["task_id"]
        if not isinstance(task_id, str) or task_id not in by_id or task_id in selected:
            raise DatasetUnavailable("Calibration selection must reuse unique tasks")
        task = by_id[task_id]
        if (
            row["split"] != "development"
            or task.split != "development"
            or row["task_sha256"] != task_digest(task)
            or row["required_human_dimensions"] != list(HUMAN_DIMENSIONS)
        ):
            raise DatasetUnavailable("Calibration source or rubric pin is invalid")
        kind = row["teaching_purpose"]
        if kind not in ("positive", "negative", "borderline"):
            raise DatasetUnavailable("Unknown calibration teaching purpose")
        if any(
            row[key] is not None
            for key in (
                "variant_response",
                "observation_sha256",
                "human_label",
                "judge_suggestion",
            )
        ):
            raise DatasetUnavailable(
                "A prepared worksheet cannot invent observations or labels"
            )
        if any(
            not isinstance(row[key], str) or not row[key].strip()
            for key in ("expected_response_variant_instruction", "review_focus")
        ):
            raise DatasetUnavailable(
                "Teaching transformation and review focus are required"
            )
        selected.add(task_id)
        kinds[kind] += 1
    if dict(kinds) != {"positive": 4, "negative": 4, "borderline": 4}:
        raise DatasetUnavailable(
            "The planned teaching coverage requires four of each kind"
        )
    return {
        "status": "prepared_unlabelled_worksheet",
        "selected_existing_tasks": len(selected),
        "adds_evaluation_tasks": 0,
        "teaching_purposes": dict(kinds),
        "actual_human_labels": 0,
        "judge_suggestions": 0,
        "calibration_status": "not_run",
        "agreement": None,
        "suggestions_enabled": False,
    }


def load_calibration_plan() -> tuple[dict[str, Any], dict[str, Any]]:
    """Read the fixed public worksheet; never accept a supplied file path."""
    manifest, tasks, _ = load_bundle()
    plan = _json(_read(ROOT, "evals/calibration-plan.json"))
    audit = audit_calibration_plan(
        plan, tasks, manifest["public_files"]["development"]["sha256"]
    )
    return plan, audit


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-complete", action="store_true")
    args = parser.parse_args()
    _, _, audit = load_bundle()
    print(json.dumps(audit, indent=2))
    if args.require_complete and not audit["complete_150_ready"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
