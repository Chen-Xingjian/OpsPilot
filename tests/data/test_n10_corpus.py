"""Validate frozen public retrieval labels without using retrieval implementation."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
FIXTURE_PATH = REPO / "data/retrieval/n10-dev-v1.json"
FIXTURE_SHA256 = "147a35bd6c49f43416afa10afb8b127f23a7beacbe275420d5fc49b9042210be"
FIXTURE: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
POLICIES: dict[tuple[str, int], dict[str, Any]] = {
    (row["document_id"], row["version"]): row
    for row in (
        json.loads(line)
        for line in (REPO / "data/processed/n05/policies.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    )
}


def checksum(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def test_public_query_freeze_and_upstream_sources_have_not_changed() -> None:
    assert hashlib.sha256(FIXTURE_PATH.read_bytes()).hexdigest() == FIXTURE_SHA256
    assert (FIXTURE_PATH.with_suffix(".sha256")).read_text().split()[0] == (
        FIXTURE_SHA256
    )
    upstream = FIXTURE["upstream"]
    assert checksum(REPO / upstream["manifest_path"]) == upstream["manifest_sha256"]
    assert (
        checksum(REPO / upstream["policy_records_path"])
        == (upstream["policy_records_sha256"])
    )
    assert len(FIXTURE["sources"]) == 28
    source_keys = set()
    for source in FIXTURE["sources"]:
        key = (source["document_id"], source["version"])
        assert key not in source_keys
        source_keys.add(key)
        assert checksum(REPO / source["source_path"]) == source["source_sha256"]
        assert POLICIES[key]["source_sha256"] == source["source_sha256"]
    assert source_keys == set(POLICIES)


def test_related_public_sources_are_reserved_for_development_together() -> None:
    assert FIXTURE["split"] == "development"
    policy = FIXTURE["origin_group_policy"]
    assert policy["origin_group"] == "n05-public-synthetic-policy"
    assert policy["split"] == "development"
    assert policy["topic_groups_are_not_independent_heldout_origins"] is True
    groups = {group["source_group"]: group for group in FIXTURE["source_groups"]}
    assert len(groups) == 12
    for source in FIXTURE["sources"]:
        group = groups[source["source_group"]]
        assert group["origin_group"] == policy["origin_group"]
        assert source["origin_group"] == policy["origin_group"]
        assert group["split"] == "development"
        assert source["document_id"] in group["document_ids"]
        assert len(group["document_ids"]) == 2
    for case in FIXTURE["cases"]:
        assert case["origin_group"] == policy["origin_group"]
        assert case["split"] == "development"
        assert case["source_group"] in groups


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda case: case["id"])
def test_manually_labeled_passages_exist_and_have_the_declared_scope(
    case: dict[str, Any],
) -> None:
    context = case["context"]
    observed = datetime.fromisoformat(context["as_of"])
    assert observed.tzinfo is not None
    for passage in case["relevant_passages"]:
        policy = POLICIES[(passage["document_id"], passage["version"])]
        assert policy["org_id"] == context["org_id"]
        assert policy["region"] == context["region"]
        assert context["role"] in policy["acl_roles"]
        assert policy["status"] == "published"
        assert datetime.fromisoformat(policy["valid_from"]) <= observed
        assert policy["valid_to"] is None or observed < datetime.fromisoformat(
            policy["valid_to"]
        )
        source = (REPO / "data/processed/n05" / policy["source_path"]).read_text(
            encoding="utf-8"
        )
        # Inspect original sections directly; do not invoke the document loader.
        heading = "## " + passage["paragraph_id"] + "\n"
        assert source.count(heading) == 1
        paragraph = source.split(heading, 1)[1].split("\n## ", 1)[0].strip()
        assert passage["anchor_text"] in paragraph
    for passage in case["forbidden_passages"]:
        policy = POLICIES[(passage["document_id"], passage["version"])]
        reason = passage["reason"]
        if reason == "other_organization":
            assert policy["org_id"] != context["org_id"]
        elif reason == "other_region":
            assert policy["region"] != context["region"]
        elif reason == "role_not_in_acl":
            assert context["role"] not in policy["acl_roles"]
        elif reason == "expired_version":
            assert policy["valid_to"] is not None
            assert datetime.fromisoformat(policy["valid_to"]) <= observed
        elif reason == "future_version":
            assert observed < datetime.fromisoformat(policy["valid_from"])
        else:
            pytest.fail(f"Unsupported denial oracle: {reason}")


def test_scope_and_unknown_cases_cannot_be_counted_as_ranking_or_generation() -> None:
    cases = FIXTURE["cases"]
    assert len({case["id"] for case in cases}) == len(cases) == 12
    assert Counter(case["kind"] for case in cases) == {
        "ranking": 8,
        "scope_denial": 3,
        "no_relevant_evidence": 1,
    }
    for case in cases:
        assert case["generation_status"] == "not_run"
        assert bool(case["relevant_passages"]) == (case["kind"] == "ranking")
        if case["kind"] == "scope_denial":
            assert case["forbidden_passages"]
    assert FIXTURE["retrieval_contract"]["score_labeled_cases_only"] is True
    assert FIXTURE["retrieval_contract"]["return_count"] == 5
    assert FIXTURE["retrieval_contract"]["generation_status"] == "not_run"


def test_boundary_and_organization_variants_preserve_opposing_manual_oracles() -> None:
    cases = {case["id"]: case for case in FIXTURE["cases"]}
    current = cases["N10-DEV-01"]["relevant_passages"][0]
    historical = cases["N10-DEV-02"]["relevant_passages"][0]
    boundary = cases["N10-DEV-03"]["relevant_passages"][0]
    other_org = cases["N10-DEV-05"]["relevant_passages"][0]
    assert current["version"] == boundary["version"] == 2
    assert historical["version"] == 1
    assert current["document_id"] == historical["document_id"] == "syn-policy-a-01"
    assert other_org["document_id"] == "syn-policy-b-01"
    assert "12 hours" in current["anchor_text"]
    assert "24 hours" in historical["anchor_text"]
    assert "24 hours" in other_org["anchor_text"]
