"""Inspect local cloud-candidate evidence consistency without contacting a cloud."""

import argparse
import json
import os
import re
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from scripts.release_gate import (
    EvidenceError,
    canonical_hash,
    source_snapshot,
    unique_object,
)

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 65536
MAX_AGE = timedelta(hours=24)
MODEL_ID = "apac.amazon.nova-lite-v1:0"
HEX = re.compile(r"[a-f0-9]{64}")
IDENTIFIER = re.compile(r"[a-f0-9]{32}")
SCENARIOS = (
    (
        "N24-S01",
        "Own order and selected model explanation",
        (
            "owned_order_matches",
            "policy_provenance_matches",
            "deterministic_finding_matches",
            "selected_model_generated",
            "actual_provider_usage_observed",
            "no_effect_performed",
        ),
    ),
    (
        "N24-S02",
        "Unknown and inaccessible orders",
        (
            "unknown_not_found",
            "foreign_not_found",
            "unowned_not_found",
            "no_order_facts",
        ),
    ),
    (
        "N24-S03",
        "Analyst raw-order and workflow denial",
        (
            "raw_order_forbidden",
            "answer_forbidden",
            "enqueue_forbidden",
            "no_order_facts",
        ),
    ),
    (
        "N24-S04",
        "Write request verification",
        (
            "invalid_csrf_forbidden",
            "wrong_origin_forbidden",
            "no_run_or_effect_created",
        ),
    ),
    (
        "N24-S05",
        "Exact confirmation and idempotent result",
        (
            "preview_has_no_ticket",
            "human_exact_confirmation",
            "committed_ticket_matches",
            "same_key_replay_same_ticket",
            "single_persisted_effect",
        ),
    ),
    (
        "N24-S06",
        "Superseded draft rejection",
        (
            "changed_draft_requires_confirmation",
            "old_grant_conflict",
            "no_ticket_created",
        ),
    ),
    (
        "N24-S07",
        "Explicit cancellation",
        (
            "human_cancel_observed",
            "persisted_cancelled",
            "no_ticket_created",
            "confirmation_after_cancel_rejected",
        ),
    ),
    (
        "N24-S08",
        "Lost confirmation response recovery",
        (
            "real_server_accepted_before_browser_drop",
            "client_outcome_unknown",
            "stored_outcome_recovered",
            "same_ticket_after_reload",
            "one_confirmation_submission",
        ),
    ),
    (
        "N24-S09",
        "Analyst aggregate and guidance",
        (
            "organization_scope",
            "periods_and_denominators_match",
            "difference_matches",
            "permitted_guidance_only",
            "raw_order_forbidden",
            "keyboard_and_reflow_usable",
            "model_not_used",
        ),
    ),
    (
        "N24-S10",
        "Unknown metrics and parameter/session boundaries",
        (
            "empty_cohort_rates_null",
            "forged_scope_rejected",
            "sql_metric_rejected",
            "overlapping_periods_rejected",
            "logout_unauthenticated",
            "stale_result_cleared",
            "model_not_used",
        ),
    ),
)


class CandidateError(ValueError):
    """Only a fixed safe code may be reported; never echo supplied content."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise CandidateError(code)


def object_fields(value: Any, names: set[str], code: str) -> dict[str, Any]:
    require(type(value) is dict and set(value) == names, code)
    return dict(value)


def read_bounded(path: Path) -> dict[str, Any]:
    require(not any(p.is_symlink() for p in (path, *path.parents)), "symlink_input")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode), "nonregular_input")
        require(info.st_size <= MAX_BYTES, "input_too_large")
        content = stream.read(MAX_BYTES + 1)
    require(len(content) <= MAX_BYTES, "input_too_large")
    try:
        value = json.loads(content, object_pairs_hook=unique_object)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise CandidateError("invalid_json") from error
    require(type(value) is dict, "invalid_json_object")
    return dict(value)


def moment(value: Any, now: datetime) -> datetime:
    require(type(value) is str and len(value) <= 40, "invalid_timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise CandidateError("invalid_timestamp") from error
    require(parsed.utcoffset() == timedelta(0), "timestamp_requires_utc")
    require(timedelta(0) <= now - parsed <= MAX_AGE, "stale_or_future_evidence")
    return parsed


def public_origin(value: Any) -> None:
    require(type(value) is str and len(value) <= 253, "invalid_cloud_origin")
    try:
        parsed = urlsplit(value)
        host, port = parsed.hostname or "", parsed.port
    except ValueError as error:
        raise CandidateError("invalid_cloud_origin") from error
    require(
        parsed.scheme == "https"
        and value == "https://" + host
        and port is None
        and re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host
        )
        is not None
        and not host.endswith(
            (".localhost", ".local", ".internal", ".test", ".invalid", ".example")
        )
        and not any(
            host == name or host.endswith("." + name)
            for name in ("example.com", "example.net", "example.org")
        ),
        "invalid_cloud_origin",
    )


def context_record(value: Any, source: dict[str, Any]) -> dict[str, Any]:
    context = object_fields(
        value,
        {
            "origin",
            "account_id",
            "region",
            "deployment_id",
            "source_tree_sha256",
            "source_commit",
            "configuration_sha256",
            "fixture_manifest_sha256",
            "selected_model_id",
            "images",
        },
        "invalid_context_fields",
    )
    public_origin(context["origin"])
    account, deployment = context["account_id"], context["deployment_id"]
    require(
        type(account) is str
        and re.fullmatch(r"[0-9]{12}", account) is not None
        and account != "0" * 12,
        "invalid_account",
    )
    require(context["region"] == "ap-southeast-1", "wrong_region")
    require(
        type(deployment) is str
        and re.fullmatch(r"opspilot-demo-[a-z0-9-]{1,16}", deployment) is not None,
        "invalid_deployment",
    )
    require(
        source["status"] == "clean_commit"
        and type(context["source_commit"]) is str
        and re.fullmatch(r"[a-f0-9]{40}", context["source_commit"]) is not None
        and context["source_tree_sha256"] == source["tree_sha256"]
        and context["source_commit"] == source["commit"],
        "source_mismatch",
    )
    for field in ("configuration_sha256", "fixture_manifest_sha256"):
        require(
            type(context[field]) is str and HEX.fullmatch(context[field]) is not None,
            "invalid_context_digest",
        )
    require(context["selected_model_id"] == MODEL_ID, "wrong_selected_model")
    require(
        context["fixture_manifest_sha256"]
        == source["files"].get("data/processed/n05/manifest.json"),
        "fixture_manifest_mismatch",
    )
    images = object_fields(context["images"], {"api", "web"}, "invalid_image_fields")
    for name, image in images.items():
        prefix = (
            f"{account}.dkr.ecr.ap-southeast-1.amazonaws.com/"
            f"{deployment}/{name}@sha256:"
        )
        require(
            type(image) is str
            and image.startswith(prefix)
            and HEX.fullmatch(image[len(prefix) :]) is not None,
            "invalid_registry_digest",
        )
    return context


def identifiers(value: Any, *, run: bool = False) -> None:
    require(type(value) is list and len(value) <= 32, "invalid_identifiers")
    pattern = re.compile(r"run-[a-f0-9]{32}") if run else IDENTIFIER
    require(
        all(
            type(item) is str and pattern.fullmatch(item) is not None for item in value
        ),
        "invalid_identifiers",
    )
    require(len(set(value)) == len(value), "duplicate_identifiers")


def observations(
    value: Any, context: dict[str, Any], source: dict[str, Any], now: datetime
) -> list[dict[str, Any]]:
    envelope = object_fields(
        value,
        {"schema_version", "recorded_at", "context", "cases"},
        "invalid_evidence_fields",
    )
    require(
        envelope["schema_version"] == "opspilot-cloud-observations-v1",
        "wrong_evidence_schema",
    )
    recorded = moment(envelope["recorded_at"], now)
    require(context_record(envelope["context"], source) == context, "context_mismatch")
    cases = envelope["cases"]
    require(type(cases) is list and len(cases) == len(SCENARIOS), "ten_cases_required")
    result = []
    for row, (identifier, title, expected) in zip(cases, SCENARIOS, strict=True):
        item = object_fields(
            row,
            {
                "id",
                "status",
                "started_at",
                "finished_at",
                "environment",
                "rehearsal",
                "interception",
                "request_ids",
                "trace_ids",
                "run_ids",
                "assertions",
            },
            "invalid_case_fields",
        )
        require(item["id"] == identifier, "missing_duplicate_or_reordered_case")
        require(
            item["environment"] == "cloud" and item["rehearsal"] is False,
            "rehearsal_not_cloud_evidence",
        )
        require(
            item["status"] in {"passed", "failed", "not_run"}, "invalid_case_status"
        )
        interception = (
            "drop_confirm_response_after_real_server_response"
            if identifier == "N24-S08"
            else "none"
        )
        require(
            item["interception"] == interception, "unapproved_response_interception"
        )
        assertions = object_fields(
            item["assertions"], set(expected), "invalid_assertion_fields"
        )
        for key in ("request_ids", "trace_ids", "run_ids"):
            identifiers(item[key], run=key == "run_ids")
        if item["status"] == "not_run":
            require(
                item["started_at"] is None
                and item["finished_at"] is None
                and all(v is None for v in assertions.values())
                and not any(item[k] for k in ("request_ids", "trace_ids", "run_ids")),
                "not_run_has_results",
            )
        else:
            started, finished = (
                moment(item["started_at"], now),
                moment(item["finished_at"], now),
            )
            require(started <= finished <= recorded, "invalid_case_timeline")
            require(
                all(type(v) is bool for v in assertions.values()),
                "invalid_assertion_value",
            )
            require(
                (item["status"] == "passed") == all(assertions.values()),
                "status_assertion_mismatch",
            )
            if item["status"] == "passed":
                require(
                    bool(item["request_ids"]) and bool(item["trace_ids"]),
                    "missing_correlation",
                )
                if identifier in {"N24-S05", "N24-S06", "N24-S07", "N24-S08"}:
                    require(bool(item["run_ids"]), "missing_run_correlation")
        result.append(
            {
                "id": identifier,
                "title": title,
                "reported_status": item["status"],
                "assertions": assertions,
                "actual_cloud_verification": "not_verified",
                "started_at": item["started_at"],
                "finished_at": item["finished_at"],
                "request_ids": item["request_ids"],
                "trace_ids": item["trace_ids"],
                "run_ids": item["run_ids"],
                "interception": item["interception"],
            }
        )
    return result


def assess(
    root: Path,
    context_path: Path | None,
    evidence_path: Path | None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    clock = now or datetime.now(UTC)
    require(clock.utcoffset() == timedelta(0), "assessment_clock_requires_utc")
    source = source_snapshot(root)
    report: dict[str, Any] = {
        "schema_version": "opspilot-cloud-candidate-assessment-v1",
        "node_id": "N24",
        "created_at": clock.isoformat(),
        "source_tree_sha256": source["tree_sha256"],
        "source_commit": source["commit"],
        "publication_file_count": len(source["files"]),
        "evidence_consistency": "not_supplied",
        "caller_reported_smoke_result": "not_run",
        "formal_gate": "blocked",
        "cloud_verified": False,
        "owner_acceptance": None,
        "genuine_human_review": None,
        "network_calls": 0,
        "cloud_resources_changed": False,
        "worker_restart_recovery": "not_verified",
        "blockers": [
            "trusted_remote_build_registry_and_deployment_verification_unavailable",
            "actual_identity_model_business_and_observability_not_verified",
            "worker_restart_recovery_not_verified",
            "current_revision_human_review_and_owner_acceptance_not_supplied",
        ],
        "cases": [
            {
                "id": i,
                "title": t,
                "reported_status": "not_run",
                "assertions": dict.fromkeys(keys),
                "actual_cloud_verification": "not_verified",
            }
            for i, t, keys in SCENARIOS
        ],
        "limits": [
            "This process makes no cloud or HTTP calls.",
            "Caller JSON may be consistent without being authentic or approved.",
            "Hashes and booleans do not establish remote provenance, deployment, "
            "human approval or promotion authority.",
            "Production configuration, real identity/model usage, billing and "
            "cloud delivery require actual target-bound evidence.",
            "A lost browser response does not prove worker restart or lease recovery.",
        ],
    }
    if context_path is None and evidence_path is None:
        report["blockers"].append("target_context_and_actual_observations_not_supplied")
        return report
    try:
        require(
            context_path is not None and evidence_path is not None,
            "context_and_evidence_required_together",
        )
        assert context_path is not None and evidence_path is not None
        plan = object_fields(
            read_bounded(context_path),
            {"schema_version", "prepared_at", "context"},
            "invalid_plan_fields",
        )
        require(
            plan["schema_version"] == "opspilot-cloud-candidate-context-v1",
            "wrong_plan_schema",
        )
        moment(plan["prepared_at"], clock)
        context = context_record(plan["context"], source)
        supplied = read_bounded(evidence_path)
        report["cases"] = observations(supplied, context, source, clock)
        report["declared_context"] = context
        report["input_semantic_sha256"] = {
            "context": canonical_hash(plan),
            "observations": canonical_hash(supplied),
        }
        report["evidence_consistency"] = "consistent"
        statuses = {case["reported_status"] for case in report["cases"]}
        report["caller_reported_smoke_result"] = (
            "pass"
            if statuses == {"passed"}
            else "fail"
            if "failed" in statuses
            else "incomplete"
        )
    except (
        CandidateError,
        EvidenceError,
        OSError,
        TypeError,
        KeyError,
        RecursionError,
    ):
        # Deliberately avoid echoing a JSON value, path, exception text or secret.
        report["evidence_consistency"] = "rejected"
        report["blockers"].append("supplied_evidence_failed_strict_consistency_checks")
    return report


def reserve_output(root: Path, requested: Path) -> Path:
    path = (root / requested).absolute()
    require(
        path.parent == root / "qa"
        and re.fullmatch(r"n24-candidate-[A-Za-z0-9_-]{1,64}", path.name) is not None,
        "invalid_output_location",
    )
    require(not any(p.is_symlink() for p in (path, *path.parents)), "symlink_output")
    (root / "qa").mkdir(exist_ok=True)
    path.mkdir(mode=0o700)
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--context", type=Path)
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    try:
        output = reserve_output(ROOT, args.output)
        report = assess(ROOT, args.context, args.evidence)
        report["source_unchanged_during_assessment"] = (
            source_snapshot(ROOT)["tree_sha256"] == report["source_tree_sha256"]
        )
        if not report["source_unchanged_during_assessment"]:
            report["evidence_consistency"] = "rejected"
            report["caller_reported_smoke_result"] = "not_run"
            report["blockers"].append("source_changed_during_assessment")
        descriptor = os.open(
            output / "assessment.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
        )
        with os.fdopen(descriptor, "w") as stream:
            json.dump(report, stream, indent=2)
            stream.write("\n")
        print(
            json.dumps(
                {
                    "formal_gate": "blocked",
                    "cloud_verified": False,
                    "evidence_consistency": report["evidence_consistency"],
                    "output": str(output.relative_to(ROOT) / "assessment.json"),
                }
            )
        )
        return 2
    except (CandidateError, EvidenceError, OSError, ValueError):
        print(
            '{"formal_gate":"blocked","cloud_verified":false,"error":"local_assessment_failed"}'
        )
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
