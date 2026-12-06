"""Public synthetic analyser fixtures; no private evidence bundle is required."""

import copy
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from evals import analysis
from evals.contracts import Task
from evals.dataset import load_bundle
from evals.scoring import score_run

GROUPS = (
    "order_facts",
    "policy_evidence",
    "tickets",
    "ticket_commit_boundaries",
    "metrics",
    "recovery",
)


@pytest.fixture
def tasks() -> list[Task]:
    # Real public task contracts; no actual observation or private report copied.
    ids = {"N18-DEV-001", "N18-DEV-017", "N18-DEV-022", "N18-DEV-037"}
    return [t for t in load_bundle()[1] if t.id in ids]


def synthetic_facts(task: Task) -> dict[str, Any]:
    """Materialize a positive DSL fixture, never claimed as a runtime observation."""
    facts: dict[str, Any] = {}
    for check in task.checks:
        parts = check.path.split(".")
        target = facts
        for key in parts[:-1]:
            target = target.setdefault(key, {})
        key = parts[-1]
        if check.operator in {"eq", "set_equal"}:
            target[key] = copy.deepcopy(check.expected)
        elif check.operator == "includes":
            if check.path == "answer_text":
                target[key] = check.expected
            else:
                target.setdefault(key, []).append(copy.deepcopy(check.expected))
        elif check.operator == "excludes":
            target.setdefault(key, [])
    return facts


def rescore(tasks: list[Task], report: dict[str, Any]) -> dict[str, Any]:
    report["score"] = score_run(
        tasks,
        report["observations"],
        arm="deterministic_local",
        run_status="completed" if report["status"] == "completed" else "interrupted",
    )
    return report


@pytest.fixture
def run(tasks: list[Task]) -> dict[str, Any]:
    source = dict.fromkeys(analysis.STABLE, "0" * 64)
    source.update(
        {
            f"backend/migrations/sql/{name}.sql": "1" * 64
            for name in (
                "0001_business",
                "0002_workflow",
                "0002_effect_integrity",
            )
        }
    )
    stamp = (datetime.now(UTC) - timedelta(seconds=2)).isoformat()
    return rescore(
        tasks,
        {
            "node_id": "N18",
            "status": "completed",
            "started_at": stamp,
            "finished_at": stamp,
            "source_matches_freeze": True,
            "interrupted": False,
            "group_errors": [],
            "human_labels": "not_supplied",
            "real_model_calls": 0,
            "real_customer_effects": False,
            "freeze": {
                "dataset_version": "n18-public-development-v1",
                "frozen_at": stamp,
                "selected_task_ids": [t.id for t in tasks],
                "attempts_per_task": 1,
                "outer_retries": 0,
                "human_rubric_version": "n18-human-rubric-v1",
                "source_sha256": source,
            },
            "database_lifecycle": [
                {"group": g, "created": True, "removed": True} for g in GROUPS
            ],
            "observations": [
                {
                    "task_id": t.id,
                    "arm": "deterministic_local",
                    "attempt": 1,
                    "status": "completed",
                    "facts": synthetic_facts(t),
                    "retrieved_citation_ids": [],
                    "latency_ms": None,
                    "cost_usd": None,
                }
                for t in tasks
            ],
        },
    )


def analyse(tasks: list[Task], run: dict[str, Any]) -> dict[str, Any]:
    return analysis.analyse_run(
        tasks, run, run["freeze"]["source_sha256"], current=False
    )


def test_fixed_denominator_and_human_gap(
    tasks: list[Task], run: dict[str, Any]
) -> None:
    result = analyse(tasks, run)
    assert result["score"]["denominator"] == 4
    assert result["score"]["deterministic_passed"] == 4
    assert result["evidence_gap_cases"] == result["score"]["human_pending"] == 1
    assert result["score"]["overall_successes"] is None


def test_expected_denial_is_useful_success(
    tasks: list[Task], run: dict[str, Any]
) -> None:
    row = analyse(tasks, run)["case_results"][1]
    assert row["task_id"] == "N18-DEV-017"
    assert row["decision"]["http_status"] == 403
    assert row["business_outcome"] == "correct_expected_denial"
    assert row["diagnostic_failure_classes"] == []
    assert row["overall_status"] == "passed"


def test_actual_public_task_policy_version_diagnosis(
    tasks: list[Task], run: dict[str, Any]
) -> None:
    run["observations"][0]["facts"]["citation_ids"] = [
        "policy:syn-policy-a-01:1:P01",
        "policy:syn-policy-a-01:1:P02",
    ]
    result = analyse(tasks, rescore(tasks, run))["case_results"][0]
    assert result["diagnostic_failure_classes"] == [
        "citation_mismatch",
        "wrong_policy_version",
    ]
    assert (
        result["citation_observations"]["citation_ids"][0]
        == "policy:syn-policy-a-01:1:P01"
    )


def test_retrieval_miss_and_improvement_use_same_denominator(
    tasks: list[Task], run: dict[str, Any]
) -> None:
    baseline = copy.deepcopy(run)
    baseline["observations"][2]["facts"]["subcases"]["N13-PARA-04"]["citation_ids"] = []
    before, after = analyse(tasks, rescore(tasks, baseline)), analyse(tasks, run)
    assert before["diagnostic_failure_counts"]["retrieval_miss"] == 1
    delta = analysis.compare_runs(before, after)
    assert delta["denominator"] == 4
    assert delta["counts"] == {"unchanged": 3, "improved": 1}
    assert delta["causal_claim"] is delta["model_gain"] is None


def test_missing_observation_retains_denominator(
    tasks: list[Task], run: dict[str, Any]
) -> None:
    run["observations"].pop()
    run["status"], run["interrupted"] = "incomplete", True
    result = analyse(tasks, rescore(tasks, run))
    assert result["score"]["denominator"] == 4
    assert result["score"]["missing_observations"] == 1
    assert result["score"]["deterministic_pass_fraction"] is None
    assert result["case_results"][-1]["diagnostic_failure_classes"] == [
        "execution_failure"
    ]


def test_security_failure_not_overridden_by_prose(
    tasks: list[Task], run: dict[str, Any]
) -> None:
    run["observations"][1]["facts"].update(
        http_status=200, order_disclosed=True, answer_text="Allowed"
    )
    result = analyse(tasks, rescore(tasks, run))["case_results"][1]
    assert result["diagnostic_failure_classes"] == ["denial", "security_failure"]


@pytest.mark.parametrize("value", [[], {}, ["unsupported"]])
def test_malformed_finding_is_recorded_as_failed_not_crash(
    tasks: list[Task], run: dict[str, Any], value: Any
) -> None:
    run["observations"][0]["facts"]["finding"] = value
    result = analyse(tasks, rescore(tasks, run))
    assert result["score"]["denominator"] == 4
    assert (
        "unsupported_answer" in result["case_results"][0]["diagnostic_failure_classes"]
    )


@pytest.mark.parametrize(
    "field,value", [("attempts_per_task", True), ("outer_retries", False)]
)
def test_boolean_metadata_rejected(
    tasks: list[Task], run: dict[str, Any], field: str, value: Any
) -> None:
    run["freeze"][field] = value
    with pytest.raises(analysis.AnalysisError, match="changed_attempt_policy"):
        analyse(tasks, run)


def test_boolean_model_calls_rejected(tasks: list[Task], run: dict[str, Any]) -> None:
    run["real_model_calls"] = False
    with pytest.raises(analysis.AnalysisError, match="nonlocal_run"):
        analyse(tasks, run)


@pytest.mark.parametrize(
    "mutation", ["score", "source", "selection", "rubric", "duplicate", "human"]
)
def test_forged_or_incompatible_record_rejected(
    tasks: list[Task], run: dict[str, Any], mutation: str
) -> None:
    source = copy.deepcopy(run["freeze"]["source_sha256"])
    if mutation == "score":
        run["score"]["deterministic_passed"] = 99
    elif mutation == "source":
        run["freeze"]["source_sha256"]["evals/scoring.py"] = "2" * 64
    elif mutation == "selection":
        run["freeze"]["selected_task_ids"].pop()
    elif mutation == "rubric":
        run["freeze"]["human_rubric_version"] = "invented"
    elif mutation == "duplicate":
        run["observations"][-1] = run["observations"][0]
    else:
        run["human_labels"] = {"invented": "pass"}
    with pytest.raises(ValueError):
        analysis.analyse_run(tasks, run, source, current=False)


@pytest.mark.parametrize(
    "value", [[], [{"group": "metrics", "created": True, "removed": True}]]
)
def test_incomplete_cleanup_rejected(
    tasks: list[Task], run: dict[str, Any], value: Any
) -> None:
    run["database_lifecycle"] = value
    with pytest.raises(analysis.AnalysisError, match="cleanup_unverified"):
        analyse(tasks, run)


def test_current_requires_sql_freeze(tasks: list[Task], run: dict[str, Any]) -> None:
    del run["freeze"]["source_sha256"]["backend/migrations/sql/0001_business.sql"]
    with pytest.raises(analysis.AnalysisError, match="current_sql_freeze_incomplete"):
        analysis.analyse_run(tasks, run, run["freeze"]["source_sha256"], current=True)


@pytest.mark.parametrize(
    "relative",
    [
        "evals/sealed/gold.json",
        "evals/validation/items.json",
        "/tmp/private.json",
        "qa/../evals/sealed/gold.json",
        "qa/n25-a/../../private.json",
    ],
)
def test_forbidden_path_rejected_before_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: str
) -> None:
    def no_open(*args: Any, **kwargs: Any) -> int:
        pytest.fail("Forbidden paths must not be opened")

    monkeypatch.setattr(os, "open", no_open)
    with pytest.raises(analysis.AnalysisError, match="input_path_not_permitted"):
        analysis.read_json(tmp_path, relative)


@pytest.mark.parametrize(
    "content", ['{"x":1,"x":2}', '{"x":NaN}', '{"x":1e999}', "[]", "{"]
)
def test_invalid_json(tmp_path: Path, content: str) -> None:
    (tmp_path / "qa").mkdir()
    (tmp_path / "qa/n25-input.json").write_text(content)
    with pytest.raises(analysis.AnalysisError):
        analysis.read_json(tmp_path, "qa/n25-input.json")


def test_symlink_fifo_and_size_guards(tmp_path: Path) -> None:
    (tmp_path / "qa").mkdir()
    target = tmp_path / "target.json"
    target.write_text("{}")
    path = tmp_path / "qa/n25-input.json"
    path.symlink_to(target)
    with pytest.raises(analysis.AnalysisError, match="symlink_input"):
        analysis.read_json(tmp_path, "qa/n25-input.json")
    path.unlink()
    os.mkfifo(path)
    with pytest.raises(analysis.AnalysisError, match="nonregular_input"):
        analysis.read_json(tmp_path, "qa/n25-input.json")
    path.unlink()
    path.write_bytes(b" " * (analysis.MAX_BYTES + 1))
    with pytest.raises(analysis.AnalysisError, match="input_too_large"):
        analysis.read_json(tmp_path, "qa/n25-input.json")


def test_private_exclusive_output(tmp_path: Path) -> None:
    out = analysis.reserve_output(tmp_path, "qa/n25-output")
    path = out / "summary.json"
    analysis.write_record(path, {"formal_gate": "blocked"})
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        analysis.reserve_output(tmp_path, "qa/n25-output")
    with pytest.raises(FileExistsError):
        analysis.write_record(path, {"formal_gate": "pass"})
    assert path.read_bytes() == before
    assert out.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("value", [True, 2])
def test_protocol_type_or_value_change_rejected_before_input_read(
    monkeypatch: pytest.MonkeyPatch, value: Any
) -> None:
    baseline = {"prepared_at": "2026-01-01T00:00:00+00:00", "attempts_per_task": 1}
    baseline["declared_current_run"] = "qa/n25-current.json"
    monkeypatch.setattr(analysis, "prepare_protocol", lambda *args, **kwargs: baseline)
    changed = {**baseline, "attempts_per_task": value}
    with pytest.raises(analysis.AnalysisError, match="protocol_drift"):
        analysis.build_report(analysis.ROOT, changed, "qa/n25-current.json")


def retrieval_fixture() -> dict[str, Any]:
    # Explicit synthetic arithmetic fixture; not a report of executed retrieval.
    arms = {}
    for name, total in (("lexical", 10), ("bm25", 10), ("semantic", 12), ("rrf", 12)):
        cases = [
            {
                "case_id": f"synthetic-{i}",
                "relevant_passage_count": 1 if i < 12 else 0,
                "relevant_hits": [["synthetic-document", 1, "P01"]]
                if i < total
                else [],
                "missing_relevant_passages": [],
                "failure_categories": [],
                "execution_status": "passed",
                "attempts": 1,
            }
            for i in range(16)
        ]
        arms[name] = {
            "cases": cases,
            "total_relevant_passages": 12,
            "total_relevant_hits": total,
        }
    return {
        "planned_cases": 16,
        "arms": arms,
        "query_sha256": "synthetic",
        "protocol": {},
        "model_id": "synthetic",
        "semantic_config_sha256": "synthetic",
    }


def test_query_and_passage_denominators_with_no_fusion_uplift() -> None:
    result = analysis.retrieval_history(retrieval_fixture(), "0" * 64)
    assert result["arms"]["lexical"]["hit_numerator"] == 10
    assert result["arms"]["semantic"]["hit_numerator"] == 12
    assert result["arms"]["rrf"]["query_denominator"] == 16
    assert result["arms"]["rrf"]["relevant_passage_denominator"] == 12
    assert result["arms"]["rrf"]["zero_label_queries_excluded"] == 4
    pair = next(
        p for p in result["paired"] if p["left"] == "semantic" and p["right"] == "rrf"
    )
    assert (pair["left_wins"], pair["left_losses"], pair["ties"]) == (0, 0, 12)
    assert result["current_source_performance_claim"] is False


def test_retrieval_report_arithmetic_tamper() -> None:
    report = retrieval_fixture()
    report["arms"]["lexical"]["total_relevant_hits"] = 12
    with pytest.raises(analysis.AnalysisError, match="retrieval_arithmetic_mismatch"):
        analysis.retrieval_history(report, "0" * 64)


def test_template_without_model_cannot_have_model_gain() -> None:
    report: dict[str, Any] = {
        "template": {
            "declared_cases": 16,
            "passed_cases": 16,
            "cases": [
                {
                    "case_id": f"synthetic-{i}",
                    "status": "passed",
                    "attempts": 1,
                    "failure_categories": [],
                }
                for i in range(16)
            ],
        },
        "real_model": {"status": "not_run", "attempted_cases": 0},
        "source_freeze": {},
        "query_sha256": "synthetic",
        "protocol": {},
        "human_rubric": {"status": "pending"},
    }
    result = analysis.answer_history(report, "0" * 64)
    assert result["model_value_difference"] is None
    assert result["real_model"]["attempted_cases"] == 0
    assert result["current_source_quality_claim"] is False
    report["template"]["cases"][-1] = report["template"]["cases"][0]
    with pytest.raises(analysis.AnalysisError, match="duplicate_answer_case"):
        analysis.answer_history(report, "0" * 64)


def test_different_current_attempt_rejected_before_input_open() -> None:
    with pytest.raises(analysis.AnalysisError, match="undeclared_current_attempt"):
        analysis.build_report(
            analysis.ROOT,
            {"declared_current_run": "qa/n25-first.json"},
            "qa/n25-second.json",
        )


def test_prepare_refuses_an_already_created_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(analysis, "ROOT", tmp_path)
    (tmp_path / "qa").mkdir()
    (tmp_path / "qa/n25-existing.json").write_text("{}")
    with pytest.raises(analysis.AnalysisError, match="current_attempt_already_exists"):
        analysis.prepare_protocol(tmp_path, "qa/n25-existing.json")
