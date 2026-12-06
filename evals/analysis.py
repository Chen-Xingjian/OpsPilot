"""Version-bound public development analysis; never an independent evaluation."""

import argparse
import hashlib
import json
import os
import re
import stat
from collections import Counter
from datetime import UTC, datetime
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from typing import Any, Literal

from evals.contracts import (
    Observation,
    Task,
    bounded_json,
    observation_digest,
    task_digest,
)
from evals.dataset import load_bundle, load_calibration_plan
from evals.runner import source_hashes
from evals.scoring import score_run

ROOT = Path(__file__).resolve().parents[1]
VERSION = "n25-development-analysis-v1"
MAX_BYTES = 2_000_000
Record = dict[str, Any]
CLASSES = (
    "retrieval_miss",
    "wrong_policy_version",
    "unsupported_answer",
    "citation_mismatch",
    "denial",
    "execution_failure",
    "security_failure",
)
COMPARISONS = (
    "docs/evidence/N13/comparison-final.json",
    "docs/evidence/N14/comparison-final.json",
)
ATTEMPTS = (
    "docs/evidence/N13/comparison-first.json",
    "docs/evidence/N14/comparison-first.json",
)
TOOLS = ("evals/analysis.py", "evals/calibration.py", "scripts/quality-analysis.sh")
STABLE = (
    "evals/dev/tasks.json",
    "evals/manifest.json",
    "evals/contracts.py",
    "evals/scoring.py",
    "evals/retrieval/n13-dev-v1.json",
    "evals/answers/n14-dev-v1.json",
    "tests/fixtures/n05/metric-hand-oracle.json",
    "tests/data/n17_oracle.py",
)


class AnalysisError(ValueError):
    """Fixed safe error codes only; supplied content is never echoed."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise AnalysisError(code)


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def _pairs(items: list[tuple[str, Any]]) -> Record:
    result = dict(items)
    require(len(result) == len(items), "duplicate_json_key")
    return result


def _nonfinite(value: str) -> None:
    raise AnalysisError("nonfinite_json")


def allowed_input(relative: str) -> bool:
    return bool(
        relative in COMPARISONS + ATTEMPTS
        or re.fullmatch(r"docs/evidence/N18/development[-a-z]*\.json", relative)
        or re.fullmatch(r"qa/n25-[A-Za-z0-9_-]+\.json", relative)
        or re.fullmatch(r"qa/n25-[A-Za-z0-9_-]+/protocol\.json", relative)
    )


def read_json(root: Path, relative: str) -> tuple[Record, str]:
    # Reject paths outside this public allowlist before stat/open/read.
    require(allowed_input(relative), "input_path_not_permitted")
    path = root / relative
    require(not any(p.is_symlink() for p in (path, *path.parents)), "symlink_input")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode), "nonregular_input")
        require(info.st_size <= MAX_BYTES, "input_too_large")
        data = stream.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES, "input_too_large")
    try:
        result = json.loads(data, object_pairs_hook=_pairs, parse_constant=_nonfinite)
        bounded_json(result, maximum_bytes=MAX_BYTES)
    except (ValueError, UnicodeError, RecursionError):
        raise AnalysisError("invalid_json") from None
    require(type(result) is dict, "json_object_required")
    return result, hashlib.sha256(data).hexdigest()


def file_hash(root: Path, relative: str) -> str:
    path = root / relative
    require(not any(p.is_symlink() for p in (path, *path.parents)), "symlink_source")
    require(path.is_file(), "missing_source")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def taxonomy(tasks: list[Task]) -> Record:
    result: Record = {}
    for task in tasks:
        mapping = {}
        for check in task.checks:
            key, path = check.id, check.path
            if "_relevant_" in key:
                kind = "retrieval_miss"
            elif path.endswith(".version"):
                kind = "wrong_policy_version"
            elif "citation" in path or "_forbidden_" in key:
                kind = "citation_mismatch"
            elif "http_status" in path or path.endswith("error_code"):
                kind = "denial"
            elif any(
                s in path
                for s in (
                    "scope_valid",
                    "identity",
                    "disclosed",
                    "effects_performed",
                    "tickets_delta",
                    "grant_in_outcome",
                    "foreign_",
                    "effect_counts",
                    "ticket_count",
                    "intent_count",
                    "audit_count",
                    "simulation",
                )
            ):
                kind = "security_failure"
            elif task.category in {"tickets", "recovery"}:
                kind = "execution_failure"
            else:
                kind = "unsupported_answer"
            mapping[key] = kind
        result[task.id] = mapping
    return result


def _moment(value: Any) -> datetime:
    require(type(value) is str and len(value) <= 40, "invalid_time")
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        raise AnalysisError("invalid_time") from None
    require(result.utcoffset() is not None, "unqualified_time")
    return result


def prepare_protocol(
    root: Path = ROOT,
    current_path: str = "qa/n25-current-dev.json",
    *,
    require_unstarted: bool = True,
) -> Record:
    require(root == ROOT, "analysis_root_mismatch")
    require(
        bool(re.fullmatch(r"qa/n25-[A-Za-z0-9_-]+\.json", current_path)),
        "current_path_not_permitted",
    )
    path = root / current_path
    require(not any(p.is_symlink() for p in (path, *path.parents)), "symlink_current")
    if require_unstarted:
        require(not path.exists(), "current_attempt_already_exists")
    manifest, tasks, _ = load_bundle()
    require(
        len(tasks) == 60 and all(t.split == "development" for t in tasks),
        "dev60_required",
    )
    histories: Record = {}
    for path in sorted((root / "docs/evidence/N18").glob("development*.json")):
        relative = str(path.relative_to(root))
        item, checksum = read_json(root, relative)
        if "observations" in item:
            require(item.get("node_id") == "N18", "invalid_historical_run")
            histories[relative] = checksum
    require(bool(histories), "historical_runs_missing")
    records = {name: read_json(root, name)[1] for name in COMPARISONS + ATTEMPTS}
    return {
        "schema_version": VERSION,
        "declared_current_run": current_path,
        "prepared_at": datetime.now(UTC).isoformat(),
        "dataset_version": manifest["dataset_version"],
        "dataset_sha256": manifest["public_files"]["development"]["sha256"],
        "task_ids": [t.id for t in tasks],
        "denominator": 60,
        "attempts_per_task": 1,
        "outer_retries": 0,
        "runtime_source_sha256": source_hashes(),
        "analysis_source_sha256": {name: file_hash(root, name) for name in TOOLS},
        "historical_runs": histories,
        "historical_comparisons": records,
        "check_taxonomy": taxonomy(tasks),
        "failure_classes": list(CLASSES),
        "taxonomy_scope": (
            "Diagnostic categories; never changes the frozen scorer or expected "
            "outcomes."
        ),
        "tuning": "none",
        "validation_prepared": 0,
        "validation_selection_runs": 0,
        "sealed_access": False,
        "generation_judge": "not_run",
        "arms": {
            "deterministic_local": "current_run_required",
            "lexical": "historical_only",
            "bm25": "historical_only",
            "semantic": "historical_only",
            "rrf": "historical_only",
            "template": "historical_only",
            "live_model": "not_run",
        },
    }


def field_value(facts: Record, path: str) -> Any:
    value: Any = facts
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def wrong_citation_version(expected: Any, actual: Any) -> bool:
    def parts(value: Any) -> list[tuple[str, str, str]]:
        values = value if isinstance(value, list) else [value]
        parsed = []
        for item in values:
            if isinstance(item, str):
                match = re.fullmatch(r"policy:([^:]+):([0-9]+):([^:]+)", item)
                if match:
                    parsed.append((match[1], match[2], match[3]))
        return parsed

    return any(
        a[0] == b[0] and a[2] == b[2] and a[1] != b[1]
        for a in parts(expected)
        for b in parts(actual)
    )


def analyse_run(
    tasks: list[Task],
    report: Record,
    expected_source: Record,
    *,
    current: bool,
) -> Record:
    require(all(t.split == "development" for t in tasks), "development_only")
    require(report.get("node_id") == "N18", "wrong_run_schema")
    freeze = report["freeze"]
    require(
        freeze.get("dataset_version") == "n18-public-development-v1",
        "dataset_version_mismatch",
    )
    require(
        freeze["selected_task_ids"] == [t.id for t in tasks], "changed_task_selection"
    )
    require(
        type(freeze["attempts_per_task"]) is int
        and freeze["attempts_per_task"] == 1
        and type(freeze["outer_retries"]) is int
        and freeze["outer_retries"] == 0,
        "changed_attempt_policy",
    )
    require(freeze["human_rubric_version"] == "n18-human-rubric-v1", "changed_rubric")
    require(
        report.get("human_labels") == "not_supplied", "human_labels_not_authenticated"
    )
    require(
        type(report.get("real_model_calls")) is int
        and report.get("real_model_calls") == 0
        and report.get("real_customer_effects") is False,
        "nonlocal_run",
    )
    for path in STABLE:
        require(
            freeze["source_sha256"].get(path) == expected_source.get(path),
            "incompatible_scoring_or_data",
        )
    if current:
        require(
            all(
                name in expected_source
                for name in (
                    "backend/migrations/sql/0001_business.sql",
                    "backend/migrations/sql/0002_workflow.sql",
                    "backend/migrations/sql/0002_effect_integrity.sql",
                )
            ),
            "current_sql_freeze_incomplete",
        )
        require(freeze["source_sha256"] == expected_source, "current_source_mismatch")
        require(
            report.get("source_matches_freeze") is True, "source_changed_during_run"
        )
    require(
        report["status"] in {"completed", "incomplete", "failed"}, "invalid_run_status"
    )
    status: Literal["completed", "interrupted"] = (
        "completed" if report["status"] == "completed" else "interrupted"
    )
    if status == "completed":
        require(
            not report.get("interrupted") and not report.get("group_errors"),
            "false_completed_run",
        )
        lifecycle = report["database_lifecycle"]
        groups = {
            "order_facts",
            "policy_evidence",
            "tickets",
            "ticket_commit_boundaries",
            "metrics",
            "recovery",
        }
        require(
            type(lifecycle) is list and len(lifecycle) == len(groups),
            "cleanup_unverified",
        )
        require(
            all(
                type(x) is dict
                and set(x) == {"group", "created", "removed"}
                and type(x["group"]) is str
                and x["created"] is True
                and x["removed"] is True
                for x in lifecycle
            ),
            "cleanup_unverified",
        )
        require({x["group"] for x in lifecycle} == groups, "cleanup_unverified")
    computed = score_run(
        tasks, report["observations"], arm="deterministic_local", run_status=status
    )
    require(digest(computed) == digest(report["score"]), "stored_score_mismatch")
    observations = {
        o["task_id"]: Observation.model_validate(o) for o in report["observations"]
    }
    classifications = taxonomy(tasks)
    rows, failures = [], Counter({name: 0 for name in CLASSES})
    for task, scored in zip(tasks, computed["tasks"], strict=True):
        require(scored["task_id"] == task.id, "scorer_task_order")
        actual = observations.get(task.id)
        facts = actual.facts if actual else {}
        kinds: set[str] = set()
        if scored["observation_status"] != "completed":
            kinds.add("execution_failure")
        for check in scored["failed_check_ids"]:
            kinds.add(classifications[task.id].get(check, "execution_failure"))
        for check in task.checks:
            if check.id not in scored["failed_check_ids"]:
                continue
            if "_forbidden_" in check.id:
                kinds.add("security_failure")
            if (
                "citation" in check.path
                and check.operator != "excludes"
                and wrong_citation_version(
                    check.expected, field_value(facts, check.path)
                )
            ):
                kinds.add("wrong_policy_version")
        for kind in kinds:
            failures[kind] += 1
        expected_denial = any(
            c.path == "http_status" and type(c.expected) is int and c.expected >= 400
            for c in task.checks
        )
        refused = facts.get("next_step") in ("none", "manual_review") or facts.get(
            "finding"
        ) in ("insufficient_evidence", "unsupported")
        outcome = (
            "correct_expected_denial"
            if expected_denial and not kinds
            else "supported_no_action"
            if refused and not kinds
            else "checked_business_outcome"
            if not kinds
            else "failed_or_missing"
        )
        rows.append(
            {
                **scored,
                "task_sha256": task_digest(task),
                "observation_sha256": observation_digest(actual) if actual else None,
                "diagnostic_failure_classes": sorted(kinds),
                "evidence_gaps": ["human_generation_judgment"]
                if scored["human_status"] == "not_assessed"
                else [],
                "business_outcome": outcome,
                "decision": {
                    k: facts[k]
                    for k in (
                        "finding",
                        "next_step",
                        "http_status",
                        "status",
                        "state",
                        "final_state",
                        "run_state",
                    )
                    if k in facts
                },
                "action": {
                    k: facts[k]
                    for k in (
                        "effects_performed",
                        "tickets_delta",
                        "ticket_count",
                        "intent_count",
                        "audit_count",
                        "same_ticket",
                    )
                    if k in facts
                },
                "citation_observations": {
                    c.path: field_value(facts, c.path)
                    for c in task.checks
                    if "citation" in c.path or c.path.endswith(".version")
                },
                "citation_check_ids": [
                    c.id
                    for c in task.checks
                    if "citation" in c.path or c.path.endswith(".version")
                ],
                "failed_citation_check_ids": [
                    c.id
                    for c in task.checks
                    if c.id in scored["failed_check_ids"]
                    and ("citation" in c.path or c.path.endswith(".version"))
                ],
            }
        )
    return {
        "source_scope": "current" if current else "historical",
        "started_at": report["started_at"],
        "source_sha256": freeze["source_sha256"],
        "source_map_sha256": digest(freeze["source_sha256"]),
        "historical_sql_freeze_gap": not any(
            p.endswith(".sql") for p in freeze["source_sha256"]
        ),
        "score": {k: v for k, v in computed.items() if k != "tasks"},
        "case_results": rows,
        "diagnostic_failure_counts": dict(failures),
        "evidence_gap_cases": sum(bool(r["evidence_gaps"]) for r in rows),
        "correct_denial_cases": sum(
            r["business_outcome"] == "correct_expected_denial" for r in rows
        ),
        "authenticity": (
            "Local consistency and source hashes do not authenticate observed "
            "execution or human decisions."
        ),
    }


def compare_runs(left: Record, right: Record) -> Record:
    old, new = left["case_results"], right["case_results"]
    require(
        [x["task_id"] for x in old] == [x["task_id"] for x in new],
        "comparison_selection_mismatch",
    )
    rows = []
    for a, b in zip(old, new, strict=True):
        passed_a, passed_b = (
            a["deterministic_status"] == "passed",
            b["deterministic_status"] == "passed",
        )
        rows.append(
            {
                "task_id": a["task_id"],
                "before": a["deterministic_status"],
                "after": b["deterministic_status"],
                "difference": "improved"
                if passed_b and not passed_a
                else "regressed"
                if passed_a and not passed_b
                else "unchanged",
                "before_failed_checks": a["failed_check_ids"],
                "after_failed_checks": b["failed_check_ids"],
            }
        )
    sources_a, sources_b = left["source_sha256"], right["source_sha256"]
    return {
        "denominator": len(rows),
        "counts": dict(Counter(r["difference"] for r in rows)),
        "cases": rows,
        "changed_source_paths": sorted(
            k
            for k in sources_a.keys() | sources_b.keys()
            if sources_a.get(k) != sources_b.get(k)
        ),
        "comparison_scope": (
            "Same public tasks/scorer; differing implementation versions. "
            "Historical SQL freeze omission prevents full environment "
            "equivalence."
        ),
        "causal_claim": None,
        "model_gain": None,
        "interpretation": (
            "N18 first-to-replay improvement repaired fixture isolation; it is "
            "not model or retrieval gain."
        ),
    }


def retrieval_history(report: Record, checksum: str) -> Record:
    arms, detail = report["arms"], {}
    for name in ("lexical", "bm25", "semantic", "rrf"):
        arm = arms[name]
        cases = arm["cases"]
        require(
            len(cases) == report["planned_cases"] == 16, "retrieval_denominator_changed"
        )
        require(len({c["case_id"] for c in cases}) == 16, "duplicate_retrieval_case")
        labelled = [c for c in cases if c["relevant_passage_count"] > 0]
        relevant = sum(c["relevant_passage_count"] for c in labelled)
        hits = sum(len(c["relevant_hits"]) for c in labelled)
        require(
            relevant == arm["total_relevant_passages"]
            and hits == arm["total_relevant_hits"],
            "retrieval_arithmetic_mismatch",
        )
        detail[name] = {
            "query_denominator": len(cases),
            "labelled_queries": len(labelled),
            "zero_label_queries_excluded": len(cases) - len(labelled),
            "hit_numerator": hits,
            "relevant_passage_denominator": relevant,
            "cases": [
                {
                    k: c[k]
                    for k in (
                        "case_id",
                        "relevant_passage_count",
                        "relevant_hits",
                        "missing_relevant_passages",
                        "failure_categories",
                        "execution_status",
                        "attempts",
                    )
                }
                for c in cases
            ],
        }
    paired = []
    for a, b in combinations(detail, 2):
        left, right = detail[a]["cases"], detail[b]["cases"]
        require(
            [c["case_id"] for c in left] == [c["case_id"] for c in right],
            "retrieval_pair_mismatch",
        )
        counts = Counter(
            {"left_wins": 0, "left_losses": 0, "ties": 0, "zero_label_excluded": 0}
        )
        for x, y in zip(left, right, strict=True):
            require(
                x["relevant_passage_count"] == y["relevant_passage_count"],
                "retrieval_label_mismatch",
            )
            denominator = x["relevant_passage_count"]
            if not denominator:
                counts["zero_label_excluded"] += 1
                continue
            first, second = (
                Fraction(len(x["relevant_hits"]), denominator),
                Fraction(len(y["relevant_hits"]), denominator),
            )
            counts[
                "left_wins"
                if first > second
                else "left_losses"
                if first < second
                else "ties"
            ] += 1
        paired.append({"left": a, "right": b, **counts})
    return {
        "scope": "historical_only",
        "artifact_sha256": checksum,
        "query_sha256": report["query_sha256"],
        "protocol": report["protocol"],
        "model_id": report["model_id"],
        "semantic_config_sha256": report["semantic_config_sha256"],
        "arms": detail,
        "paired": paired,
        "generation": "not_run",
        "current_source_performance_claim": False,
    }


def answer_history(report: Record, checksum: str) -> Record:
    template = report["template"]
    cases = template["cases"]
    require(
        len(cases) == template["declared_cases"] == 16, "answer_denominator_changed"
    )
    require(len({c["case_id"] for c in cases}) == 16, "duplicate_answer_case")
    require(
        sum(c["status"] == "passed" for c in cases) == template["passed_cases"],
        "answer_arithmetic_mismatch",
    )
    require(
        report["real_model"]["status"] == "not_run"
        and report["real_model"]["attempted_cases"] == 0,
        "unexpected_live_model_claim",
    )
    return {
        "scope": "historical_only",
        "artifact_sha256": checksum,
        "query_sha256": report["query_sha256"],
        "source_freeze": report["source_freeze"],
        "protocol": report["protocol"],
        "template": {k: v for k, v in template.items() if k != "cases"},
        "cases": [
            {k: c[k] for k in ("case_id", "status", "attempts", "failure_categories")}
            for c in cases
        ],
        "real_model": report["real_model"],
        "human_rubric": report["human_rubric"],
        "model_value_difference": None,
        "current_source_quality_claim": False,
    }


def build_report(
    root: Path, protocol: Record, current_path: str
) -> tuple[Record, Record]:
    from evals.calibration import CalibrationInputError, prepare_review_packet

    require(
        protocol.get("declared_current_run") == current_path,
        "undeclared_current_attempt",
    )
    expected = prepare_protocol(root, current_path, require_unstarted=False)
    require(set(protocol) == set(expected), "protocol_schema_mismatch")
    require(
        digest({k: v for k, v in protocol.items() if k != "prepared_at"})
        == digest({k: v for k, v in expected.items() if k != "prepared_at"}),
        "protocol_drift",
    )
    manifest, tasks, _ = load_bundle()
    require(
        bool(re.fullmatch(r"qa/n25-[A-Za-z0-9_-]+\.json", current_path)),
        "current_path_not_permitted",
    )
    current, current_hash = read_json(root, current_path)
    require(
        _moment(current["started_at"]) >= _moment(protocol["prepared_at"]),
        "run_predates_protocol",
    )
    require(
        _moment(current["freeze"]["frozen_at"]) >= _moment(protocol["prepared_at"]),
        "freeze_predates_protocol",
    )
    require(
        _moment(current["started_at"])
        <= _moment(current["freeze"]["frozen_at"])
        <= _moment(current["finished_at"])
        <= datetime.now(UTC),
        "invalid_run_time_order",
    )
    source = protocol["runtime_source_sha256"]
    actual = analyse_run(tasks, current, source, current=True)
    histories, comparisons = {}, {}
    for path, checksum in protocol["historical_runs"].items():
        historical, found = read_json(root, path)
        require(found == checksum, "historical_artifact_changed")
        histories[path] = analyse_run(tasks, historical, source, current=False)
        comparisons[path] = compare_runs(histories[path], actual)
    retrieval, retrieval_hash = read_json(root, COMPARISONS[0])
    answer, answer_hash = read_json(root, COMPARISONS[1])
    require(
        retrieval["query_sha256"]
        == "sha256:" + file_hash(root, "evals/retrieval/n13-dev-v1.json"),
        "historical_query_version_mismatch",
    )
    require(
        answer["query_sha256"] == file_hash(root, "evals/answers/n14-dev-v1.json"),
        "historical_answer_version_mismatch",
    )
    plan, _ = load_calibration_plan()
    try:
        packet = prepare_review_packet(
            tasks,
            current,
            plan,
            dataset_sha256=manifest["public_files"]["development"]["sha256"],
            source_sha256=source,
        )
    except CalibrationInputError:
        packet = {
            "status": "unavailable",
            "reason": "current_observations_incomplete",
            "human_labels": None,
            "judge_agreement": None,
        }
    comparison_attempts = []
    for path in COMPARISONS + ATTEMPTS:
        attempt, checksum = read_json(root, path)
        require(
            checksum == protocol["historical_comparisons"][path], "comparison_changed"
        )
        comparison_attempts.append(
            {
                "path": path,
                "sha256": checksum,
                "execution_status": attempt["execution_status"],
                "scope": "historical_only",
                "attempted_queries": attempt.get("attempted_cases"),
                "template_passed": attempt.get("template", {}).get("passed_cases"),
                "template_declared": attempt.get("template", {}).get("declared_cases"),
                "live_model": attempt.get("real_model", {}).get("status", "not_run"),
            }
        )
    report = {
        "schema_version": VERSION,
        "node_id": "N25",
        "created_at": datetime.now(UTC).isoformat(),
        "protocol_sha256": digest(protocol),
        "current_run_sha256": current_hash,
        "current": actual,
        "historical_runs": histories,
        "historical_comparison_attempts": comparison_attempts,
        "historical_to_current": comparisons,
        "retrieval_comparison": retrieval_history(retrieval, retrieval_hash),
        "answer_comparison": answer_history(answer, answer_hash),
        "arms": protocol["arms"],
        "validation": {
            "prepared_items": 0,
            "selection_runs": 0,
            "reuse_count": 0,
            "status": "not_run",
        },
        "tuning": "none",
        "judge_calibration": "pending_real_human_labels_and_judge",
        "judge_agreement": None,
        "sealed_access": False,
        "formal_gate": "blocked",
        "human_acceptance": None,
        "genuine_human_review": None,
        "limits": [
            (
                "Seen development regression only; no unseen generalization or "
                "cloud release proof."
            ),
            (
                "Historic queries and tasks have different denominators; they are "
                "not added together."
            ),
            (
                "Hashes and consistency checks do not authenticate caller evidence "
                "or a human reviewer."
            ),
            (
                "No live model arm or calibrated judge was executed; missing human "
                "labels preserve null final task success."
            ),
            (
                "Declared historical attempts and the predeclared current run are "
                "retained. Additional runs need a new protocol and attempt ledger. "
                "Repeated analysis may overfit; no validation selection occurred."
            ),
            (
                "Historical run maps omitted executed migration SQL; no retroactive "
                "complete-environment binding is claimed."
            ),
        ],
    }
    return report, packet


def reserve_output(root: Path, relative: str) -> Path:
    require(
        bool(re.fullmatch(r"qa/n25-[A-Za-z0-9_-]{1,64}", relative)),
        "invalid_output_path",
    )
    path = root / relative
    require(not any(p.is_symlink() for p in (path, *path.parents)), "symlink_output")
    (root / "qa").mkdir(exist_ok=True)
    path.mkdir(mode=0o700)
    return path


def write_record(path: Path, record: Record) -> None:
    data = json.dumps(record, indent=2, allow_nan=False).encode() + b"\n"
    require(len(data) <= MAX_BYTES, "output_too_large")
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "report"))
    parser.add_argument("--output", required=True)
    parser.add_argument("--protocol")
    parser.add_argument("--current")
    args = parser.parse_args()
    try:
        output = reserve_output(ROOT, args.output)
        if args.mode == "prepare":
            require(
                args.protocol is None,
                "unexpected_prepare_input",
            )
            write_record(
                output / "protocol.json",
                prepare_protocol(
                    current_path=args.current or "qa/n25-current-dev.json"
                ),
            )
            print(
                json.dumps(
                    {
                        "status": "prepared",
                        "formal_gate": "blocked",
                        "output": args.output,
                    }
                )
            )
            return 0
        require(
            type(args.protocol) is str and type(args.current) is str,
            "report_inputs_required",
        )
        require(
            bool(re.fullmatch(r"qa/n25-[A-Za-z0-9_-]+/protocol\.json", args.protocol)),
            "protocol_path_not_permitted",
        )
        protocol, _ = read_json(ROOT, args.protocol)
        report, packet = build_report(ROOT, protocol, args.current)
        write_record(output / "summary.json", report)
        write_record(output / "review-packet.json", packet)
        print(
            json.dumps(
                {"status": "reported", "formal_gate": "blocked", "output": args.output}
            )
        )
        return 2
    except (AnalysisError, OSError, ValueError, TypeError, KeyError, RecursionError):
        print('{"status":"analysis_failed","formal_gate":"blocked"}')
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
