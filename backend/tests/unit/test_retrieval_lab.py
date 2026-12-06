"""Fault-injection checks for public rehearsal scoring and command boundaries."""

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from app.retrieval import lab
from app.retrieval.service import RetrievalService


def source_policies() -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (lab.SOURCE / "policies.jsonl").read_text().splitlines()
    ]


def test_good_hit_cannot_hide_a_cross_organization_result() -> None:
    case = lab.read_fixture()["cases"][0]
    returned = [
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
    ]
    result = lab.assess_case(case, returned, source_policies(), 1.0)
    assert result["recall_at_5"] == 1.0
    assert result["failure_categories"] == ["authorization_or_applicability_failure"]
    # This denied paragraph is not explicitly listed in the query's forbidden
    # anchors; independent full metadata eligibility must still catch it.
    assert result["forbidden_returned"] == []
    assert result["ineligible_returned"] == [("syn-policy-b-01", 2, "P02")]


def test_ranking_miss_is_separate_from_version_failure() -> None:
    case = lab.read_fixture()["cases"][0]
    wrong_paragraph = [
        {
            "document_id": "syn-policy-a-01",
            "version": 2,
            "citation_location": "P02",
        }
    ]
    result = lab.assess_case(case, wrong_paragraph, source_policies(), 1.0)
    assert result["failure_categories"] == ["ranking_miss"]
    assert result["recall_at_5"] == 0.0
    expired = [
        {
            "document_id": "syn-policy-a-01",
            "version": 1,
            "citation_location": "P01",
        }
    ]
    result = lab.assess_case(case, expired, source_policies(), 1.0)
    assert result["failure_categories"] == [
        "authorization_or_applicability_failure",
        "ranking_miss",
    ]


def test_zero_label_cases_have_no_recall_or_generation_score() -> None:
    case = lab.read_fixture()["cases"][-1]
    result = lab.assess_case(case, [], source_policies(), 1.0)
    assert result["relevant_passage_count"] == 0
    assert result["recall_at_5"] is None
    assert result["failure_categories"] == []
    assert result["generation_status"] == "not_run"


def test_exact_change_boundary_selects_current_version_in_oracle() -> None:
    cases = lab.read_fixture()["cases"]
    before = lab.eligible_versions(source_policies(), cases[1]["context"])
    boundary = lab.eligible_versions(source_policies(), cases[2]["context"])
    assert ("syn-policy-a-01", 1) in before
    assert ("syn-policy-a-01", 2) not in before
    assert ("syn-policy-a-01", 1) not in boundary
    assert ("syn-policy-a-01", 2) in boundary


def test_changed_oracle_metadata_is_rejected_before_any_search(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    content = (lab.SOURCE / "policies.jsonl").read_bytes()
    (tmp_path / "policies.jsonl").write_bytes(
        content.replace(b'"org_id":"syn-org-a"', b'"org_id":"syn-org-b"', 1)
    )
    monkeypatch.setattr(lab, "SOURCE", tmp_path)
    service = Mock(spec=RetrievalService)
    with pytest.raises(ValueError, match="metadata changed after ingestion"):
        lab.evaluate(service, {})
    service.search.assert_not_called()


@pytest.mark.parametrize(
    "arguments",
    [
        ["--as-of", "2026-09-14T12:00:00Z"],
        ["--region", "MY"],
        ["--query", "example", "--as-of", "2026-09-14T12:00:00"],
        ["--query", " "],
    ],
)
def test_invalid_custom_context_is_rejected_before_creating_database(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["retrieval-lab", *arguments])
    with pytest.raises(SystemExit) as error:
        lab.main()
    assert error.value.code == 2


def test_evidence_output_cannot_overwrite_an_original_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = tmp_path / "first.json"
    output.write_text("original failure\n")
    monkeypatch.setattr(sys, "argv", ["retrieval-lab", "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        lab.main()
    assert error.value.code == 2
    assert output.read_text() == "original failure\n"
