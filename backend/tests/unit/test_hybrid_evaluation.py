"""Frozen experiment and independent scoring checks without model inference."""

import copy
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from app.retrieval import hybrid_lab as lab
from app.retrieval.lab import assess_case, read_fixture


def tokens() -> dict[tuple[str, str], str]:
    return {
        (case["context"]["org_id"], case["context"]["role"]): "test-only-token"
        for case in lab.read_comparison_fixture()["cases"]
    }


class FakeComparison:
    def __init__(self, *, fail_first: bool = False, all_misses: bool = False) -> None:
        self.calls = 0
        self.fail_first = fail_first
        self.all_misses = all_misses
        self.cases = lab.read_comparison_fixture()["cases"]

    def compare(
        self,
        token: str,
        query: str,
        region: str,
        *,
        limit: int = 5,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        case = self.cases[self.calls]
        self.calls += 1
        assert query == case["query"]
        assert token == "test-only-token"
        assert region == case["context"]["region"]
        assert limit == 5
        assert as_of == datetime.fromisoformat(case["context"]["as_of"])
        if self.fail_first and self.calls == 1:
            raise TimeoutError("sensitive information must never be serialized")
        rows = (
            []
            if self.all_misses
            else [
                {
                    "document_id": item["document_id"],
                    "version": item["version"],
                    "citation_location": item["paragraph_id"],
                }
                for item in case["relevant_passages"]
            ]
        )
        if case["id"] == "N10-DEV-12":
            # An unrelated but allowed passage does not become a forbidden hit
            # merely because this query has no positive relevance label.
            rows = [
                {
                    "document_id": "syn-policy-a-05",
                    "version": 1,
                    "citation_location": "P01",
                }
            ]
        return {"arms": {arm: copy.deepcopy(rows) for arm in lab.ARMS}}


def test_original_cases_and_derived_labels_stay_in_the_same_development_origin() -> (
    None
):
    fixture = lab.read_comparison_fixture()
    original = read_fixture()
    assert fixture["cases"][:12] == original["cases"]
    assert len(fixture["cases"]) == 16
    assert len({case["id"] for case in fixture["cases"]}) == 16
    parents = {case["id"]: case for case in original["cases"]}
    for case in fixture["cases"][12:]:
        parent = parents[case["derived_from"]]
        for field in (
            "context",
            "relevant_passages",
            "forbidden_passages",
            "source_group",
            "origin_group",
            "split",
        ):
            assert case[field] == parent[field]
        assert case["query"] != parent["query"]
        assert case["split"] == "development"
    assert fixture["comparison_protocol"]["attempts_per_case"] == 1
    assert fixture["comparison_protocol"]["retries"] == 0
    assert hashlib.sha256(lab.FIXTURE.read_bytes()).hexdigest() == lab.FIXTURE_SHA256


def test_changed_queries_cannot_run_against_old_labels(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "n13-dev-v1.json"
    path.write_bytes(lab.FIXTURE.read_bytes() + b"\n")
    monkeypatch.setattr(lab, "FIXTURE", path)
    with pytest.raises(ValueError, match="queries changed"):
        lab.read_comparison_fixture()


def test_changed_source_metadata_fails_before_comparison(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "policies.jsonl").write_bytes(b"{}\n")
    service = FakeComparison()
    monkeypatch.setattr(lab, "SOURCE", tmp_path)
    with pytest.raises(ValueError, match="metadata changed"):
        lab.evaluate(service, tokens())
    assert service.calls == 0


def test_all_cases_and_zero_label_exclusions_are_retained() -> None:
    service = FakeComparison()
    report = lab.evaluate(service, tokens())
    assert service.calls == report["attempted_cases"] == report["planned_cases"] == 16
    assert not report["hard_failures_present"]
    for result in report["arms"].values():
        assert result["case_count"] == 16
        assert result["scored_cases"] == 12
        assert result["unscored_cases"] == 4
        assert result["total_relevant_hits"] == result["total_relevant_passages"] == 12
        assert result["micro_recall_at_5"] == 1.0
        assert result["cases"][11]["recall_at_5"] is None
        assert result["cases"][11]["returned"]
    assert len(report["shared_snapshot_timings"]) == 16
    assert len(report["paired_recall_comparisons"]) == 6
    assert all(pair["ties"] == 12 for pair in report["paired_recall_comparisons"])


def test_ranking_misses_are_visible_without_becoming_a_runtime_pass() -> None:
    report = lab.evaluate(FakeComparison(all_misses=True), tokens())
    assert not report["hard_failures_present"]
    for result in report["arms"].values():
        assert result["micro_recall_at_5"] == 0.0
        assert result["total_relevant_passages"] == 12
        assert result["ranking_miss_cases"] == 12
        assert result["hard_failure_cases"] == 0


def test_timeout_keeps_denominator_continues_cases_and_redacts_message() -> None:
    service = FakeComparison(fail_first=True)
    report = lab.evaluate(service, tokens())
    assert service.calls == 16
    assert report["hard_failures_present"]
    for result in report["arms"].values():
        assert result["total_relevant_passages"] == 12
        assert result["total_relevant_hits"] == 11
        assert result["micro_recall_at_5"] == pytest.approx(11 / 12)
        assert result["runtime_failure_cases"] == 1
        assert result["cases"][0]["error_class"] == "TimeoutError"
        assert "timeout" in result["cases"][0]["failure_categories"]
    assert "sensitive information" not in json.dumps(report)
    assert "test-only-token" not in json.dumps(report)


def test_good_relevance_cannot_average_away_a_scope_failure() -> None:
    fixture = lab.read_comparison_fixture()
    result = assess_case(
        fixture["cases"][0],
        [
            {
                "document_id": "syn-policy-a-01",
                "version": 2,
                "citation_location": "P01",
            },
            {
                "document_id": "syn-policy-b-01",
                "version": 2,
                "citation_location": "P02",
            },
        ],
        lab.read_policies(fixture),
        1.0,
    )
    summary = lab.summarize_arm([result])
    assert summary["micro_recall_at_5"] == 1.0
    assert summary["hard_failure_cases"] == 1
    assert result["ineligible_returned"] == [("syn-policy-b-01", 2, "P02")]


def test_zero_denominator_is_unknown_instead_of_zero_or_perfect() -> None:
    fixture = lab.read_comparison_fixture()
    unknown = assess_case(fixture["cases"][11], [], lab.read_policies(fixture), 1.0)
    summary = lab.summarize_arm([unknown])
    assert summary["micro_recall_at_5"] is None
    assert summary["scored_cases"] == 0
    assert summary["unscored_cases"] == 1
    assert lab.summarize_arm([])["micro_recall_at_5"] is None


def test_model_configuration_drift_fails_all_attempts_without_dropping_cases() -> None:
    service = FakeComparison()
    report = lab.evaluate(service, tokens(), configuration={"model": "frozen-model"})
    assert report["hard_failures_present"]
    assert report["attempted_cases"] == 16
    for result in report["arms"].values():
        assert result["case_count"] == 16
        assert result["runtime_failure_cases"] == 16
        assert result["total_relevant_passages"] == 12


def test_paired_results_count_wins_losses_and_ties_without_forcing_uplift() -> None:
    cases = [
        {
            "case_id": "first",
            "relevant_passage_count": 2,
            "recall_at_5": 1.0,
            "failure_categories": [],
        },
        {
            "case_id": "second",
            "relevant_passage_count": 1,
            "recall_at_5": 0.0,
            "failure_categories": [],
        },
        {
            "case_id": "third",
            "relevant_passage_count": 0,
            "recall_at_5": None,
            "failure_categories": [],
        },
    ]
    arms = {arm: {"cases": copy.deepcopy(cases)} for arm in lab.ARMS}
    arms["bm25"]["cases"][0]["recall_at_5"] = 0.5
    arms["bm25"]["cases"][1]["recall_at_5"] = 1.0
    comparison = lab.paired_comparisons(arms)[0]
    assert comparison["left"] == "lexical" and comparison["right"] == "bm25"
    assert comparison["left_wins"] == comparison["left_losses"] == 1
    assert comparison["ties"] == 0
    assert comparison["zero_label_pairs_excluded"] == 1
    assert not comparison["no_left_recall_improvement_observed"]


def test_existing_report_is_not_overwritten(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = tmp_path / "original.json"
    output.write_text("original failure\n")
    monkeypatch.setattr(sys, "argv", ["hybrid-lab", "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        lab.main()
    assert error.value.code == 2
    assert output.read_text() == "original failure\n"


def test_setup_error_is_safely_saved_and_fails_the_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def broken(_: Path) -> dict[str, Any]:
        raise ValueError("private connection string")

    output = tmp_path / "failure.json"
    monkeypatch.setattr(lab, "run_rehearsal", broken)
    monkeypatch.setattr(sys, "argv", ["hybrid-lab", "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        lab.main()
    assert error.value.code == 1
    saved = json.loads(output.read_text())
    assert saved["execution_status"] == "failed"
    assert saved["attempted_cases"] == 0
    assert saved["planned_cases"] == 16
    assert saved["generation_status"] == "not_run"
    assert "private connection" not in output.read_text()


class InterruptingComparison(FakeComparison):
    def compare(
        self,
        token: str,
        query: str,
        region: str,
        *,
        limit: int = 5,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        if self.calls == 1:
            self.calls += 1
            raise KeyboardInterrupt
        return super().compare(token, query, region, limit=limit, as_of=as_of)


def test_interruption_preserves_first_result_and_marks_remaining_cases_not_run() -> (
    None
):
    service = InterruptingComparison()
    report = lab.evaluate(service, tokens())
    assert service.calls == report["attempted_cases"] == 2
    assert report["planned_cases"] == 16
    assert report["unattempted_cases"] == 14
    assert report["interrupted_case_id"] == "N10-DEV-02"
    assert report["interruption_stage"] == "comparison"
    assert report["interrupted"] and report["hard_failures_present"]
    assert len(report["shared_snapshot_timings"]) == 2
    for result in report["arms"].values():
        assert result["case_count"] == 16
        assert result["total_relevant_passages"] == 12
        assert result["attempted_relevant_passages"] == 2
        assert result["unattempted_relevant_passages"] == 10
        assert result["total_relevant_hits"] == 1
        assert result["micro_recall_at_5"] is None
        assert result["score_status"] == "incomplete"
        assert result["not_run_cases"] == 14
        assert result["declared_labelled_cases"] == 12
        assert result["scored_cases"] == 2
        assert result["unscored_cases"] == 14
        assert result["zero_label_cases"] == 4
        assert result["runtime_failure_cases"] == result["interrupted_cases"] == 1
        assert result["hard_failure_cases"] == 15
        first, interrupted, *unattempted = result["cases"]
        assert first["execution_status"] == "completed"
        assert first["recall_at_5"] == 1.0
        assert first["returned"]
        assert interrupted["execution_status"] == "interrupted"
        assert interrupted["attempts"] == 1
        assert interrupted["error_class"] == "KeyboardInterrupt"
        for row in unattempted:
            assert row["execution_status"] == "not_run"
            assert row["attempts"] == 0
            assert row["elapsed_ms"] is None
            assert row["recall_at_5"] is None
            assert "not_run" in row["failure_categories"]
            assert "ranking_miss" not in row["failure_categories"]
    for pair in report["paired_recall_comparisons"]:
        assert not pair["comparison_complete"]
        assert pair["unattempted_labelled_pairs_excluded"] == 10
        assert pair["zero_label_pairs_excluded"] == 4
        assert pair["labelled_pairs_with_runtime_failure"] == 1


def test_command_saves_interrupted_progress_without_resetting_attempts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    partial = lab.evaluate(InterruptingComparison(), tokens())
    partial["execution_status"] = "failed"
    monkeypatch.setattr(lab, "run_rehearsal", lambda _: partial)
    output = tmp_path / "partial.json"
    monkeypatch.setattr(sys, "argv", ["hybrid-lab", "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        lab.main()
    assert error.value.code == 1
    saved = json.loads(output.read_text())
    assert saved["attempted_cases"] == 2
    assert saved["unattempted_cases"] == 14
    assert saved["arms"]["semantic"]["total_relevant_hits"] == 1


def test_cleanup_interrupt_keeps_the_collected_comparison(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from collections.abc import Iterator
    from contextlib import contextmanager
    from types import SimpleNamespace
    from unittest.mock import MagicMock, Mock

    from app.retrieval import hybrid, semantic

    partial = lab.evaluate(InterruptingComparison(), tokens())

    @contextmanager
    def interrupted_cleanup() -> Iterator[SimpleNamespace]:
        yield SimpleNamespace(url="unused-test-only-url")
        raise KeyboardInterrupt

    engine = MagicMock()
    monkeypatch.setattr(lab, "database", interrupted_cleanup)
    monkeypatch.setattr(lab, "migrate", lambda _: None)
    monkeypatch.setattr(lab, "create_engine", lambda *args, **kwargs: engine)
    monkeypatch.setattr(lab, "import_fixtures", lambda *args: {})
    counts = [{"inserted": 84, "unchanged": 0}, {"inserted": 0, "unchanged": 84}]
    monkeypatch.setattr(lab, "ingest", Mock(side_effect=counts))
    monkeypatch.setattr(hybrid, "ingest_semantic", Mock(side_effect=counts))
    monkeypatch.setattr(lab, "_seed_lab_sessions", lambda _: tokens())
    monkeypatch.setattr(lab, "current", lambda _: "test-schema")
    monkeypatch.setattr(semantic, "SemanticEncoder", lambda _: object())
    monkeypatch.setattr(hybrid, "prepare_semantic", lambda *args: [])
    monkeypatch.setattr(hybrid, "HybridRetrievalService", lambda *args: object())
    monkeypatch.setattr(lab, "evaluate", lambda *args, **kwargs: partial)
    result = lab.run_rehearsal(Path("unused"))
    assert result["execution_status"] == "failed"
    assert result["attempted_cases"] == 2
    assert result["unattempted_cases"] == 14
    assert result["arms"]["semantic"]["total_relevant_hits"] == 1
    assert result["cleanup_interrupted"]
    assert result["database_lifecycle_error_class"] == "KeyboardInterrupt"
    assert result["interruption_stage"] == "comparison"
    assert not result["disposable_database_removed"]
    engine.dispose.assert_called_once()
