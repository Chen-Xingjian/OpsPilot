"""Pure review of sanitized aggregate arithmetic; never an evaluator or approval."""

import hashlib
import json
import math
import re
import sys
from collections.abc import Sequence
from typing import Any, NoReturn, cast

type Record = dict[str, Any]
SCHEMA = "n32-sanitized-aggregate-v1"
RESULT_SCHEMA = "n32-aggregate-review-v1"
MAX_BYTES = 16_384
ERROR_MESSAGE = "Aggregate input rejected."
COUNTS = {
    "order_facts": 18,
    "policy_evidence": 12,
    "tickets": 12,
    "metrics": 12,
    "recovery": 6,
}
BINDINGS = {
    "candidate_digest",
    "build_digest",
    "configuration_digest",
    "scorer_digest",
    "rubric_digest",
    "dataset_digest",
    "freeze_digest",
}
Z_95 = 1.959963984540054


class AggregateReviewError(ValueError):
    """Fixed redacted error; never includes supplied keys, values or paths."""


def _reject() -> NoReturn:
    raise AggregateReviewError(ERROR_MESSAGE)


def _require(condition: bool) -> None:
    if not condition:
        _reject()


def _object(value: Any, keys: set[str]) -> Record:
    _require(type(value) is dict and set(value) == keys)
    return cast(Record, value)


def _count(value: Any, maximum: int = 60, minimum: int = 0) -> int:
    _require(type(value) is int and minimum <= value <= maximum)
    return cast(int, value)


def _boolean(value: Any) -> bool:
    _require(type(value) is bool)
    return cast(bool, value)


def _digest(value: Any) -> str:
    _require(
        type(value) is str and re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None
    )
    return cast(str, value)


def _bounded(value: Any, depth: int = 0) -> None:
    _require(depth <= 6)
    if type(value) is dict:
        _require(len(value) <= 32)
        for key, item in value.items():
            _require(type(key) is str and len(key) <= 64)
            _bounded(item, depth + 1)
    elif type(value) is str:
        _require(len(value) <= 128)
    elif type(value) is float:
        _require(math.isfinite(value))
    else:
        _require(value is None or type(value) in (bool, int))


def _pairs(items: list[tuple[str, Any]]) -> Record:
    result: Record = {}
    for key, value in items:
        _require(key not in result)
        result[key] = value
    return result


def _nonfinite(_: str) -> NoReturn:
    _reject()


def _parse(document: str) -> Record:
    try:
        _require(type(document) is str and len(document.encode()) <= MAX_BYTES)
        value = json.loads(
            document, object_pairs_hook=_pairs, parse_constant=_nonfinite
        )
        _bounded(value)
        return _object(
            value,
            {
                "schema_version",
                "evidence_kind",
                "binding",
                "categories",
                "observed",
                "human_decisions",
                "failure_subsets",
                "security",
                "judge",
                "attempt",
                "attestations",
            },
        )
    except (ValueError, TypeError, UnicodeError, RecursionError):
        # Do not chain parser errors: their messages can contain supplied text.
        raise AggregateReviewError(ERROR_MESSAGE) from None


def _wilson(successes: int) -> Record:
    proportion = successes / 60
    square = Z_95 * Z_95
    divisor = 1 + square / 60
    center = (proportion + square / 120) / divisor
    radius = (
        Z_95
        * math.sqrt(proportion * (1 - proportion) / 60 + square / (4 * 60**2))
        / divisor
    )
    return {
        "method": "wilson_score_two_sided",
        "confidence": "0.95",
        "z": Z_95,
        "lower": f"{max(0.0, center - radius):.6f}",
        "upper": f"{min(1.0, center + radius):.6f}",
        "threshold_uses_interval": False,
    }


def review_aggregate(document: str, *, expected_binding: dict[str, str]) -> Record:
    """Validate only declared aggregates against caller-supplied expected digests.

    The caller must obtain a sanitized export in the controlled environment.
    Neither this function nor its CLI reads files or authenticates an issuer.
    Configuration digest binds the frozen model/prompt/retrieval/settings packet.
    Timeout/error subsets are disjoint known execution failures within final failures
    or human-pending slots; human adjudication is still required for all 60 tasks.
    """
    item = _parse(document)
    _require(item["schema_version"] == SCHEMA)
    _require(item["evidence_kind"] in ("synthetic_demo", "custodian_asserted"))
    expected = _object(expected_binding, BINDINGS)
    binding = _object(item["binding"], BINDINGS)
    for key in BINDINGS:
        _require(_digest(binding[key]) == _digest(expected[key]))
    categories = _object(item["categories"], set(COUNTS))
    totals = dict.fromkeys(("successes", "failures", "unobserved", "human_pending"), 0)
    for category, denominator in COUNTS.items():
        row = _object(categories[category], {"denominator", *totals})
        _require(_count(row["denominator"]) == denominator)
        values = {key: _count(row[key], denominator) for key in totals}
        _require(sum(values.values()) == denominator)
        for key, count in values.items():
            totals[key] += count
    observed = _count(item["observed"])
    decisions = _count(item["human_decisions"])
    _require(observed == 60 - totals["unobserved"])
    _require(decisions == totals["successes"] + totals["failures"])
    subsets = _object(item["failure_subsets"], {"timeouts", "execution_errors"})
    _require(
        sum(_count(v) for v in subsets.values())
        <= totals["failures"] + totals["human_pending"]
    )
    security = _object(item["security"], {"required", "passed", "failed", "not_run"})
    required = _count(security["required"], maximum=256, minimum=24)
    secured = {
        key: _count(security[key], 256) for key in ("passed", "failed", "not_run")
    }
    _require(sum(secured.values()) == required)
    judge = _object(
        item["judge"],
        {"enabled", "human_label_count", "paired_label_count", "agreements"},
    )
    enabled = _boolean(judge["enabled"])
    labels = _count(judge["human_label_count"], 1000)
    pairs = _count(judge["paired_label_count"], 1000)
    agreements = _count(judge["agreements"], 1000)
    _require(agreements <= pairs <= labels)
    arithmetic_met = labels >= 12 and pairs >= 12 and agreements * 10 >= pairs * 9
    _require(not enabled or arithmetic_met)
    attempt = _object(
        item["attempt"],
        {"index", "retained_run_digest", "prior_run_digest", "exposed", "unseen_claim"},
    )
    index = _count(attempt["index"], maximum=1000, minimum=1)
    retained = _digest(attempt["retained_run_digest"])
    prior = attempt["prior_run_digest"]
    if index == 1:
        _require(prior is None)
    else:
        _require(_digest(prior) != retained)
    exposed = _boolean(attempt["exposed"])
    unseen = _boolean(attempt["unseen_claim"])
    seen_regression = index > 1 or exposed
    _require(not unseen or not seen_regression)
    attestations = _object(
        item["attestations"],
        {"issuer_authenticated", "custody_valid", "freeze_approved", "human_verified"},
    )
    for value in attestations.values():
        _boolean(value)
    _require(
        not unseen
        or (
            attestations["custody_valid"] is True
            and attestations["freeze_approved"] is True
        )
    )
    complete = observed == decisions == 60
    successes = totals["successes"]
    return {
        "schema_version": RESULT_SCHEMA,
        "evidence_kind": item["evidence_kind"],
        "structural_validation": "passed",
        "input_digest": "sha256:"
        + hashlib.sha256(
            json.dumps(item, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "binding_matches_expected": True,
        "arithmetic": {
            "denominator": 60,
            **totals,
            "observed": observed,
            "human_decisions": decisions,
            "complete": complete,
            "known_execution_failures": dict(subsets),
            "success_fraction": f"{successes / 60:.6f}" if complete else None,
            "numeric_threshold_met": successes >= 51 if complete else None,
            "confidence_interval": _wilson(successes) if complete else None,
        },
        "security": {
            "required": required,
            **secured,
            "all_required_passed": secured["passed"] == required,
        },
        "attempt": {
            "index": index,
            "unseen_claim": unseen,
            "unseen_claim_consistent": True,
            "seen_regression": seen_regression,
        },
        "judge": {
            "enabled": enabled,
            "declared_calibration_arithmetic_met": arithmetic_met,
            "human_final_decisions_required": 60,
        },
        "verification": {
            "issuer_authenticity": "not_verified",
            "custody": "not_verified",
            "approved_freeze": "not_verified",
            "human_decisions": "not_verified",
            "first_run_provenance": "not_verified",
            "release_gate": "blocked",
        },
        "formal_acceptance": "blocked",
        "limitations": [
            "Supplied metadata and matching digests do not authenticate their issuer, "
            "custody, approved freeze, actual execution or genuine human judgments.",
            "The descriptive binomial interval makes no clustering correction. "
            "Grouped synthetic tasks are not representative production observations.",
            "The 51/60 numerical condition uses the success count, not the confidence "
            "interval lower bound. All required security checks remain separate.",
            "Local attempt metadata cannot establish a globally preserved first run. "
            "Independent custody must retain originals and verify complete history.",
            "Judge enablement is a supplied assertion, not authorization. Calibration "
            "coverage, confusion/bias analysis, actual model/prompt provenance and "
            "reviewer authenticity are not validated by agreement arithmetic.",
        ],
    }


def _demo_fixture(successes: int) -> Record:
    """Invented aggregate counts, never task content or actual evaluation evidence."""
    remaining = successes
    categories: Record = {}
    for category, denominator in COUNTS.items():
        count = min(remaining, denominator)
        categories[category] = {
            "denominator": denominator,
            "successes": count,
            "failures": denominator - count,
            "unobserved": 0,
            "human_pending": 0,
        }
        remaining -= count
    return {
        "schema_version": SCHEMA,
        "evidence_kind": "synthetic_demo",
        "binding": {
            key: "sha256:" + character * 64
            for key, character in zip(sorted(BINDINGS), "abcdef0", strict=True)
        },
        "categories": categories,
        "observed": 60,
        "human_decisions": 60,
        "failure_subsets": {"timeouts": 0, "execution_errors": 0},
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


def demonstration() -> Record:
    """Review six visibly synthetic in-memory examples without external inputs."""
    examples = [
        ("below_threshold_50_of_60", _demo_fixture(50)),
        ("at_threshold_51_of_60", _demo_fixture(51)),
        ("all_success_60_of_60", _demo_fixture(60)),
        ("pending_human_59_decided", _demo_fixture(51)),
        ("security_failure", _demo_fixture(60)),
        ("seen_repeat_after_exposure", _demo_fixture(60)),
    ]
    pending = examples[3][1]
    pending["categories"]["recovery"]["failures"] -= 1
    pending["categories"]["recovery"]["human_pending"] = 1
    pending["human_decisions"] = 59
    examples[4][1]["security"].update(passed=23, failed=1)
    examples[5][1]["attempt"].update(
        index=2, prior_run_digest="sha256:" + "2" * 64, exposed=True, unseen_claim=False
    )
    return {
        "demonstration_only": True,
        "actual_sealed_run": False,
        "cases": [
            {
                "name": name,
                "result": review_aggregate(
                    json.dumps(item), expected_binding=item["binding"]
                ),
            }
            for name, item in examples
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else list(argv)
    if arguments != ["--demo"]:
        print("aggregate-review: only --demo is supported", file=sys.stderr)
        return 2
    print(json.dumps(demonstration(), indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
