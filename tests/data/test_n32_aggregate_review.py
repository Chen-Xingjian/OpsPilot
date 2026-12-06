"""Invented aggregate-only fixtures; never custody, execution or human evidence."""

import builtins
import json
import socket
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from evals.aggregate_review import (
    ERROR_MESSAGE,
    MAX_BYTES,
    AggregateReviewError,
    main,
    review_aggregate,
)

type Record = dict[str, Any]


def fixture() -> Record:
    categories = {}
    for category, denominator, successes in [
        ("order_facts", 18, 15),
        ("policy_evidence", 12, 10),
        ("tickets", 12, 10),
        ("metrics", 12, 10),
        ("recovery", 6, 6),
    ]:
        categories[category] = {
            "denominator": denominator,
            "successes": successes,
            "failures": denominator - successes,
            "unobserved": 0,
            "human_pending": 0,
        }
    return {
        "schema_version": "n32-sanitized-aggregate-v1",
        "evidence_kind": "custodian_asserted",
        "binding": {
            "candidate_digest": "sha256:" + "a" * 64,
            "build_digest": "sha256:" + "b" * 64,
            "configuration_digest": "sha256:" + "c" * 64,
            "scorer_digest": "sha256:" + "d" * 64,
            "rubric_digest": "sha256:" + "e" * 64,
            "dataset_digest": "sha256:" + "f" * 64,
            "freeze_digest": "sha256:" + "0" * 64,
        },
        "categories": categories,
        "observed": 60,
        "human_decisions": 60,
        "failure_subsets": {"timeouts": 2, "execution_errors": 3},
        "security": {"required": 24, "passed": 24, "failed": 0, "not_run": 0},
        "judge": {
            "enabled": False,
            "human_label_count": 0,
            "paired_label_count": 0,
            "agreements": 0,
        },
        "attempt": {
            "index": 1,
            "retained_run_digest": "sha256:" + "1" * 64,
            "prior_run_digest": None,
            "exposed": False,
            "unseen_claim": True,
        },
        "attestations": {
            "issuer_authenticated": True,
            "custody_valid": True,
            "freeze_approved": True,
            "human_verified": True,
        },
    }


def review(item: Record) -> Record:
    return review_aggregate(json.dumps(item), expected_binding=fixture()["binding"])


def with_successes(successes: int) -> Record:
    item = fixture()
    remaining = successes
    for row in item["categories"].values():
        row["successes"] = min(remaining, row["denominator"])
        row["failures"] = row["denominator"] - row["successes"]
        remaining -= row["successes"]
    item["failure_subsets"] = {"timeouts": 0, "execution_errors": 0}
    return item


@pytest.mark.parametrize(
    ("successes", "lower", "upper", "meets"),
    [
        (0, "0.000000", "0.060172", False),
        (1, "0.002948", "0.088551", False),
        (50, "0.719684", "0.906868", False),
        (51, "0.738854", "0.919026", True),
        (60, "0.939828", "1.000000", True),
    ],
)
def test_independent_wilson_oracles_and_fixed_count_gate(
    successes: int, lower: str, upper: str, meets: bool
) -> None:
    # Reference roots were computed with 50-digit Decimal quadratic arithmetic:
    # (60+z²)p² - (2*k+z²)p + k²/60 = 0, z=1.959963984540054.
    result = review(with_successes(successes))
    actual = result["arithmetic"]
    assert actual["denominator"] == actual["observed"] == 60
    assert actual["human_decisions"] == 60
    assert actual["successes"] == successes
    assert actual["failures"] == 60 - successes
    assert actual["confidence_interval"] == {
        "method": "wilson_score_two_sided",
        "confidence": "0.95",
        "z": 1.959963984540054,
        "lower": lower,
        "upper": upper,
        "threshold_uses_interval": False,
    }
    assert actual["numeric_threshold_met"] is meets
    assert result["formal_acceptance"] == "blocked"


def test_all_asserted_approvals_and_matching_hashes_still_verify_no_authority() -> None:
    item = fixture()
    original = deepcopy(item)
    result = review(item)
    assert item == original
    assert result["structural_validation"] == "passed"
    assert result["binding_matches_expected"] is True
    assert result["arithmetic"]["success_fraction"] == "0.850000"
    assert result["verification"] == {
        "issuer_authenticity": "not_verified",
        "custody": "not_verified",
        "approved_freeze": "not_verified",
        "human_decisions": "not_verified",
        "first_run_provenance": "not_verified",
        "release_gate": "blocked",
    }
    assert "no clustering correction" in " ".join(result["limitations"])


@pytest.mark.parametrize("missing", ["human_pending", "unobserved"])
def test_missing_decision_or_observation_keeps_60_and_unknown_fraction(
    missing: str,
) -> None:
    item = fixture()
    row = item["categories"]["order_facts"]
    row["failures"] -= 1
    row[missing] = 1
    item["human_decisions"] = 59
    if missing == "unobserved":
        item["observed"] = 59
    result = review(item)["arithmetic"]
    assert result["successes"] == 51
    assert result["denominator"] == 60
    assert result[missing] == 1
    assert result["complete"] is False
    assert result["success_fraction"] is None
    assert result["confidence_interval"] is None
    assert result["numeric_threshold_met"] is None


def test_timeout_and_execution_errors_remain_failures() -> None:
    item = with_successes(0)
    item["failure_subsets"] = {"timeouts": 21, "execution_errors": 39}
    result = review(item)["arithmetic"]
    assert result["denominator"] == result["failures"] == 60
    assert result["success_fraction"] == "0.000000"
    item["failure_subsets"]["execution_errors"] = 40
    with pytest.raises(AggregateReviewError, match=r"^Aggregate input rejected\.$"):
        review(item)


@pytest.mark.parametrize("missing_security", ["failed", "not_run"])
def test_numerical_success_cannot_override_security(missing_security: str) -> None:
    item = with_successes(60)
    item["security"]["passed"] = 23
    item["security"][missing_security] = 1
    result = review(item)
    assert result["arithmetic"]["numeric_threshold_met"] is True
    assert result["security"]["all_required_passed"] is False
    assert result["formal_acceptance"] == "blocked"


def test_more_than_24_security_checks_are_not_dropped() -> None:
    item = fixture()
    item["security"].update(required=25, passed=24, failed=1)
    result = review(item)["security"]
    assert result["required"] == 25
    assert result["all_required_passed"] is False


@pytest.mark.parametrize(
    ("labels", "pairs", "agreements", "accepted"),
    [
        (11, 11, 11, False),
        (12, 11, 11, False),
        (12, 12, 11, True),
        (20, 20, 18, True),
        (1000, 1000, 899, False),
        (12, 13, 12, False),
    ],
)
def test_judge_arithmetic_requires_declared_pairs_without_rounding(
    labels: int, pairs: int, agreements: int, accepted: bool
) -> None:
    item = fixture()
    item["judge"].update(
        enabled=True,
        human_label_count=labels,
        paired_label_count=pairs,
        agreements=agreements,
    )
    if not accepted:
        with pytest.raises(AggregateReviewError):
            review(item)
        return
    result = review(item)
    assert result["judge"]["declared_calibration_arithmetic_met"] is True
    assert result["judge"]["human_final_decisions_required"] == 60
    assert result["verification"]["human_decisions"] == "not_verified"


def test_judge_arithmetic_does_not_fill_missing_final_human_decisions() -> None:
    item = fixture()
    item["judge"].update(
        enabled=True, human_label_count=12, paired_label_count=12, agreements=12
    )
    item["categories"]["order_facts"].update(failures=2, human_pending=1)
    item["human_decisions"] = 59
    assert review(item)["arithmetic"]["success_fraction"] is None


@pytest.mark.parametrize("kind", ["repeat", "exposure", "both"])
def test_repeat_or_exposure_cannot_claim_unseen(kind: str) -> None:
    item = fixture()
    if kind in ("repeat", "both"):
        item["attempt"].update(index=2, prior_run_digest="sha256:" + "2" * 64)
    if kind in ("exposure", "both"):
        item["attempt"]["exposed"] = True
    with pytest.raises(AggregateReviewError):
        review(item)
    item["attempt"]["unseen_claim"] = False
    result = review(item)
    assert result["attempt"]["seen_regression"] is True
    assert result["formal_acceptance"] == "blocked"


@pytest.mark.parametrize("binding", list(fixture()["binding"]))
def test_every_external_expected_digest_must_match(binding: str) -> None:
    item = fixture()
    item["binding"][binding] = "sha256:" + "9" * 64
    with pytest.raises(AggregateReviewError):
        review(item)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema_version",), "future-schema"),
        (("evidence_kind",), "approved"),
        (("categories", "order_facts", "denominator"), 17),
        (("categories", "order_facts", "successes"), 16),
        (("categories", "order_facts", "successes"), True),
        (("categories", "order_facts", "successes"), 15.0),
        (("categories", "order_facts", "successes"), "15"),
        (("categories", "order_facts", "failures"), -1),
        (("categories", "recovery", "unobserved"), 7),
        (("observed",), 59),
        (("observed",), True),
        (("human_decisions",), 59),
        (("human_decisions",), False),
        (("failure_subsets", "timeouts"), 10),
        (("security", "required"), 23),
        (("security", "required"), 257),
        (("security", "passed"), 23),
        (("security", "passed"), True),
        (("judge", "enabled"), 1),
        (("judge", "agreements"), 1),
        (("attempt", "index"), 0),
        (("attempt", "index"), 2),
        (("attempt", "index"), True),
        (("attempt", "prior_run_digest"), "sha256:" + "2" * 64),
        (("attempt", "unseen_claim"), "true"),
        (("attempt", "exposed"), 0),
        (("attestations", "custody_valid"), "true"),
        (("binding", "build_digest"), "file:///private-value"),
    ],
)
def test_inconsistent_and_coerced_values_are_rejected(
    path: tuple[str, ...], value: Any
) -> None:
    item = fixture()
    target = item
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(AggregateReviewError) as raised:
        review(item)
    assert str(raised.value) == ERROR_MESSAGE


def test_prior_and_current_retained_run_digest_must_differ() -> None:
    item = fixture()
    item["attempt"].update(index=2, unseen_claim=False)
    item["attempt"]["prior_run_digest"] = item["attempt"]["retained_run_digest"]
    with pytest.raises(AggregateReviewError):
        review(item)


@pytest.mark.parametrize(
    "path",
    [
        (),
        ("categories",),
        ("categories", "order_facts"),
        ("binding",),
        ("security",),
        ("judge",),
        ("attempt",),
        ("attestations",),
    ],
)
def test_extra_and_raw_fields_are_rejected_without_echo(path: tuple[str, ...]) -> None:
    item = fixture()
    target = item
    for key in path:
        target = target[key]
    target["private_raw_question_marker"] = "private_response_marker"
    with pytest.raises(AggregateReviewError) as raised:
        review(item)
    assert str(raised.value) == ERROR_MESSAGE
    assert "private" not in str(raised.value)


@pytest.mark.parametrize(
    "document",
    [
        '{"private_marker": "malformed',
        '{"private_marker": 1, "private_marker": 2}',
        '{"private_marker": NaN}',
        '{"private_marker": Infinity}',
        '{"private_marker": -Infinity}',
        '{"private_marker": 1e10000}',
        '{"tasks": [{"question": "private_marker"}]}',
        '"private_marker"',
        '{"x":' * 20 + "0" + "}" * 20,
        "[" * 1500 + "0" + "]" * 1500,
        '"' + "p" * MAX_BYTES + '"',
        '"\ud800"',
    ],
)
def test_parser_is_bounded_and_redacts_invalid_input(document: str) -> None:
    with pytest.raises(AggregateReviewError) as raised:
        review_aggregate(document, expected_binding=fixture()["binding"])
    assert str(raised.value) == ERROR_MESSAGE
    assert raised.value.__cause__ is None


def test_duplicate_nested_keys_and_missing_fields_are_rejected() -> None:
    document = json.dumps(fixture()).replace(
        '"observed": 60', '"observed": 60, "observed": 60'
    )
    with pytest.raises(AggregateReviewError):
        review_aggregate(document, expected_binding=fixture()["binding"])
    item = fixture()
    del item["categories"]["recovery"]
    with pytest.raises(AggregateReviewError):
        review(item)


def test_no_file_or_network_access_for_review(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("Pure aggregate review attempted external access")

    monkeypatch.setattr(builtins, "open", denied)
    monkeypatch.setattr(Path, "read_bytes", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
    assert review(fixture())["formal_acceptance"] == "blocked"


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--help"],
        ["--input", "private_marker"],
        ["--sealed"],
        ["--demo", "private_marker"],
    ],
)
def test_unsupported_cli_never_echoes_arguments(
    arguments: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(arguments) == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert result.err == "aggregate-review: only --demo is supported\n"


def test_demo_is_visibly_synthetic_and_never_formal_pass(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--demo"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    document = json.loads(output.out)
    assert document["demonstration_only"] is True
    assert document["actual_sealed_run"] is False
    cases = {case["name"]: case["result"] for case in document["cases"]}
    assert len(cases) == 6
    assert all(c["evidence_kind"] == "synthetic_demo" for c in cases.values())
    assert all(c["formal_acceptance"] == "blocked" for c in cases.values())
    assert (
        cases["below_threshold_50_of_60"]["arithmetic"]["numeric_threshold_met"]
        is False
    )
    assert cases["at_threshold_51_of_60"]["arithmetic"]["numeric_threshold_met"] is True
    assert cases["all_success_60_of_60"]["arithmetic"]["success_fraction"] == "1.000000"
    assert (
        cases["pending_human_59_decided"]["arithmetic"]["confidence_interval"] is None
    )
    assert cases["security_failure"]["security"]["all_required_passed"] is False
    assert cases["seen_repeat_after_exposure"]["attempt"]["seen_regression"] is True


def test_known_execution_failures_remain_visible_before_human_adjudication() -> None:
    item = with_successes(0)
    for row in item["categories"].values():
        row["failures"] = 0
        row["human_pending"] = row["denominator"]
    item["human_decisions"] = 0
    item["failure_subsets"] = {"timeouts": 1, "execution_errors": 1}
    result = review(item)["arithmetic"]
    assert result["observed"] == result["human_pending"] == 60
    assert result["known_execution_failures"] == {"timeouts": 1, "execution_errors": 1}
    assert result["failures"] == result["human_decisions"] == 0
    assert result["success_fraction"] is None
    assert result["numeric_threshold_met"] is None
    assert result["confidence_interval"] is None


def test_unobserved_slots_cannot_hold_known_execution_failure_counts() -> None:
    item = with_successes(0)
    for row in item["categories"].values():
        row["failures"] = 0
        row["unobserved"] = row["denominator"]
    item["human_decisions"] = item["observed"] = 0
    item["failure_subsets"] = {"timeouts": 1, "execution_errors": 0}
    with pytest.raises(AggregateReviewError):
        review(item)


@pytest.mark.parametrize("claim", ["custody_valid", "freeze_approved"])
def test_unseen_claim_rejects_declared_invalid_custody_or_freeze(claim: str) -> None:
    item = fixture()
    item["attestations"][claim] = False
    with pytest.raises(AggregateReviewError):
        review(item)
    item["attempt"]["unseen_claim"] = False
    result = review(item)
    assert result["structural_validation"] == "passed"
    assert result["verification"]["custody"] == "not_verified"
    assert result["verification"]["approved_freeze"] == "not_verified"
    assert result["formal_acceptance"] == "blocked"
