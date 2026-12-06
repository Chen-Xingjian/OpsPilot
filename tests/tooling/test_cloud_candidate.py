"""Attack local cloud evidence claims; never exercise a network or cloud account."""

import copy
import json
import os
import socket
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from scripts import cloud_candidate as candidate
from scripts.release_gate import source_snapshot

NOW = datetime(2026, 11, 1, 2, tzinfo=UTC)


@pytest.fixture
def inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, Path, dict[str, Any], dict[str, Any]]:
    root = tmp_path.resolve() / "source"
    root.mkdir()
    (root / "app.py").write_text("print('synthetic fixture')\n")
    (root / ".gitignore").write_text("qa/\n")
    fixture = root / "data/processed/n05/manifest.json"
    fixture.parent.mkdir(parents=True)
    fixture.write_text("{}\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.test",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "Synthetic fixture",
        ],
        cwd=root,
        check=True,
    )
    source = source_snapshot(root)
    context: dict[str, Any] = {
        "origin": "https://opspilot-fixture.company.dev",
        "account_id": "123456789012",
        "region": "ap-southeast-1",
        "deployment_id": "opspilot-demo-fixture",
        "source_tree_sha256": source["tree_sha256"],
        "source_commit": source["commit"],
        "configuration_sha256": "a" * 64,
        "fixture_manifest_sha256": source["files"]["data/processed/n05/manifest.json"],
        "selected_model_id": candidate.MODEL_ID,
        "images": {
            name: "123456789012.dkr.ecr.ap-southeast-1.amazonaws.com/"
            f"opspilot-demo-fixture/{name}@sha256:" + digit * 64
            for name, digit in [("api", "1"), ("web", "2")]
        },
    }
    plan: dict[str, Any] = {
        "schema_version": "opspilot-cloud-candidate-context-v1",
        "prepared_at": (NOW - timedelta(minutes=20)).isoformat(),
        "context": context,
    }
    evidence: dict[str, Any] = {
        "schema_version": "opspilot-cloud-observations-v1",
        "recorded_at": (NOW - timedelta(minutes=1)).isoformat(),
        "context": copy.deepcopy(context),
        "cases": [],
    }
    for identifier, _, assertions in candidate.SCENARIOS:
        evidence["cases"].append(
            {
                "id": identifier,
                "status": "passed",
                "started_at": (NOW - timedelta(minutes=10)).isoformat(),
                "finished_at": (NOW - timedelta(minutes=2)).isoformat(),
                "environment": "cloud",
                "rehearsal": False,
                "interception": "drop_confirm_response_after_real_server_response"
                if identifier == "N24-S08"
                else "none",
                "request_ids": ["c" * 32],
                "trace_ids": ["d" * 32],
                "run_ids": ["run-" + "e" * 32]
                if identifier in {"N24-S05", "N24-S06", "N24-S07", "N24-S08"}
                else [],
                "assertions": dict.fromkeys(assertions, True),
            }
        )
    plan_path, evidence_path = tmp_path / "context.json", tmp_path / "observations.json"
    plan_path.write_text(json.dumps(plan))
    evidence_path.write_text(json.dumps(evidence))

    def forbidden_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("A local assessment must not resolve or contact a host")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden_network)
    monkeypatch.setattr(socket, "create_connection", forbidden_network)
    return root, plan_path, evidence_path, plan, evidence


def rewrite(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
) -> dict[str, Any]:
    root, plan_path, evidence_path, plan, evidence = inputs
    plan_path.write_text(json.dumps(plan))
    evidence_path.write_text(json.dumps(evidence))
    return candidate.assess(root, plan_path, evidence_path, now=NOW)


def test_default_inspection_cannot_invent_cloud_execution(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
) -> None:
    report = candidate.assess(inputs[0], None, None, now=NOW)
    assert report["evidence_consistency"] == "not_supplied"
    assert len(report["cases"]) == 10
    assert all(
        row["reported_status"] == "not_run"
        and all(value is None for value in row["assertions"].values())
        for row in report["cases"]
    )
    assert report["formal_gate"] == "blocked" and report["cloud_verified"] is False
    assert report["network_calls"] == 0


def test_consistent_claims_are_neither_authenticity_nor_approval(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
) -> None:
    report = rewrite(inputs)
    assert report["evidence_consistency"] == "consistent"
    assert report["caller_reported_smoke_result"] == "pass"
    assert report["declared_context"] == inputs[3]["context"]
    assert (
        report["cases"][7]["interception"]
        == "drop_confirm_response_after_real_server_response"
    )
    assert report["formal_gate"] == "blocked" and report["cloud_verified"] is False
    assert report["owner_acceptance"] is None and report["genuine_human_review"] is None
    assert report["worker_restart_recovery"] == "not_verified"
    assert all(
        row["actual_cloud_verification"] == "not_verified" for row in report["cases"]
    )


def test_truthful_failed_and_unrun_claims_remain_separate(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
) -> None:
    evidence = inputs[4]
    row = evidence["cases"][0]
    row["status"] = "failed"
    row["assertions"]["selected_model_generated"] = False
    assert rewrite(inputs)["caller_reported_smoke_result"] == "fail"
    row["status"] = "not_run"
    row["started_at"] = row["finished_at"] = None
    row["assertions"] = dict.fromkeys(row["assertions"])
    row["request_ids"] = row["trace_ids"] = row["run_ids"] = []
    assert rewrite(inputs)["caller_reported_smoke_result"] == "incomplete"


@pytest.mark.parametrize(
    "origin",
    [
        "https://127.0.0.1",
        "http://cloud.company.dev",
        "https://localhost",
        "https://169.254.169.254",
        "https://[::1]",
        "https://service.localhost",
        "https://service.internal",
        "https://example.com",
        "https://user:<synthetic-placeholder>@company.dev",
        "https://company.dev:443",
        "https://company.dev/path",
        "https://company.dev?token=secret",
        "https://company.dev#secret",
    ],
)
def test_noncloud_or_credential_origins_are_rejected(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]], origin: str
) -> None:
    inputs[3]["context"]["origin"] = inputs[4]["context"]["origin"] = origin
    report = rewrite(inputs)
    assert report["evidence_consistency"] == "rejected"
    assert origin not in json.dumps(report)


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_tree_sha256", "f" * 64),
        ("source_commit", "f" * 40),
        ("region", "us-east-1"),
        ("account_id", "000000000000"),
        ("configuration_sha256", "wrong"),
        ("fixture_manifest_sha256", "wrong"),
        ("fixture_manifest_sha256", "b" * 64),
        ("selected_model_id", "fake-model"),
    ],
)
def test_wrong_source_and_unbounded_context_are_rejected(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
    field: str,
    value: str,
) -> None:
    inputs[3]["context"][field] = inputs[4]["context"][field] = value
    assert rewrite(inputs)["evidence_consistency"] == "rejected"


def test_context_image_and_configuration_must_match(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
) -> None:
    inputs[4]["context"]["configuration_sha256"] = "f" * 64
    assert rewrite(inputs)["evidence_consistency"] == "rejected"
    inputs[4]["context"] = copy.deepcopy(inputs[3]["context"])
    inputs[4]["context"]["images"]["api"] = inputs[4]["context"]["images"][
        "api"
    ].replace("123456789012", "999999999999")
    assert rewrite(inputs)["evidence_consistency"] == "rejected"


@pytest.mark.parametrize(
    "attack",
    [
        "missing",
        "duplicate",
        "reordered",
        "rehearsal",
        "local",
        "fulfilled",
        "false_pass",
        "unrun_results",
        "raw_headers",
        "secret_in_id",
        "missing_run",
        "missing_trace",
        "extra_assertion",
        "integer_truth",
        "stale",
        "future",
        "naive",
        "backwards",
    ],
)
def test_case_forgery_and_secrets_are_rejected_without_echo(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]], attack: str
) -> None:
    evidence = inputs[4]
    rows = evidence["cases"]
    row = rows[0]
    secret = "<synthetic-placeholder>"
    if attack == "missing":
        rows.pop()
    elif attack == "duplicate":
        rows[1] = copy.deepcopy(row)
    elif attack == "reordered":
        rows.reverse()
    elif attack == "rehearsal":
        row["rehearsal"] = True
    elif attack == "local":
        row["environment"] = "local"
    elif attack == "fulfilled":
        row["interception"] = "route_fulfill"
    elif attack == "false_pass":
        row["assertions"]["owned_order_matches"] = False
    elif attack == "unrun_results":
        row["status"] = "not_run"
    elif attack == "raw_headers":
        row["headers"] = {"authorization": secret}
    elif attack == "secret_in_id":
        row["request_ids"] = [secret]
    elif attack == "missing_run":
        rows[4]["run_ids"] = []
    elif attack == "missing_trace":
        row["trace_ids"] = []
    elif attack == "extra_assertion":
        row["assertions"]["human_approved"] = True
    elif attack == "integer_truth":
        row["assertions"]["owned_order_matches"] = 1
    elif attack == "stale":
        evidence["recorded_at"] = (NOW - timedelta(days=2)).isoformat()
    elif attack == "future":
        evidence["recorded_at"] = (NOW + timedelta(seconds=1)).isoformat()
    elif attack == "naive":
        evidence["recorded_at"] = "2026-11-01T01:59:00"
    elif attack == "backwards":
        row["started_at"] = NOW.isoformat()
    report = rewrite(inputs)
    assert report["evidence_consistency"] == "rejected"
    assert report["caller_reported_smoke_result"] == "not_run"
    assert secret not in json.dumps(report)


def test_top_level_approval_fields_cannot_open_gate(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
) -> None:
    inputs[4]["cloud_verified"] = True
    inputs[4]["owner_acceptance"] = True
    assert rewrite(inputs)["evidence_consistency"] == "rejected"


def test_bytes_duplicate_keys_links_and_nonregular_inputs(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]], tmp_path: Path
) -> None:
    root, plan_path, evidence_path, _, _ = inputs
    for payload in [
        b'{"cases":[],"cases":[]}',
        b" " * (candidate.MAX_BYTES + 1),
        b"[" * 1500 + b"]" * 1500,
        b"\xff",
    ]:
        evidence_path.write_bytes(payload)
        assert (
            candidate.assess(root, plan_path, evidence_path, now=NOW)[
                "evidence_consistency"
            ]
            == "rejected"
        )
    link = tmp_path / "linked.json"
    link.symlink_to(plan_path)
    assert (
        candidate.assess(root, plan_path, link, now=NOW)["evidence_consistency"]
        == "rejected"
    )
    fifo = tmp_path / "pipe.json"
    os.mkfifo(fifo)
    assert (
        candidate.assess(root, plan_path, fifo, now=NOW)["evidence_consistency"]
        == "rejected"
    )


def test_changed_source_invalidates_old_claims(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
) -> None:
    (inputs[0] / "app.py").write_text("print('modified')\n")
    assert rewrite(inputs)["evidence_consistency"] == "rejected"
    report = candidate.assess(inputs[0], None, None, now=NOW)
    assert report["source_commit"] is None


def test_output_is_exclusive_private_and_cannot_escape(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]], tmp_path: Path
) -> None:
    root = inputs[0]
    output = candidate.reserve_output(root, Path("qa/n24-candidate-case"))
    assert stat.S_IMODE(output.stat().st_mode) == 0o700
    (output / "keep.txt").write_text("original")
    with pytest.raises(FileExistsError):
        candidate.reserve_output(root, output)
    assert (output / "keep.txt").read_text() == "original"
    for path in [
        Path("../n24-candidate-escape"),
        Path("qa/../n24-candidate-escape"),
        Path("qa/n24-candidate-case/nested"),
        tmp_path / "n24-candidate-outside",
    ]:
        with pytest.raises(candidate.CandidateError):
            candidate.reserve_output(root, path)
    target = root / "qa/n24-candidate-link"
    target.symlink_to(output)
    with pytest.raises(candidate.CandidateError):
        candidate.reserve_output(root, target)


def test_cli_blocks_without_printing_input_values(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = inputs[0]
    monkeypatch.setattr(candidate, "ROOT", root)
    monkeypatch.setattr(
        sys, "argv", ["cloud_candidate", "--output", "qa/n24-candidate-cli"]
    )
    assert candidate.main() == 2
    reported = json.loads(capsys.readouterr().out)
    assert reported["formal_gate"] == "blocked" and reported["cloud_verified"] is False
    path = root / reported["output"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    original = path.read_bytes()
    assert candidate.main() == 3
    assert path.read_bytes() == original


def test_cli_detects_source_change_during_assessment(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = inputs[0]
    original = candidate.assess

    def change_after_read(*args: Any, **kwargs: Any) -> dict[str, Any]:
        report = original(*args, **kwargs)
        (root / "app.py").write_text("print('concurrent edit')\n")
        return report

    monkeypatch.setattr(candidate, "ROOT", root)
    monkeypatch.setattr(candidate, "assess", change_after_read)
    monkeypatch.setattr(
        sys, "argv", ["cloud_candidate", "--output", "qa/n24-candidate-changed"]
    )
    assert candidate.main() == 2
    pointer = json.loads(capsys.readouterr().out)
    report = json.loads((root / pointer["output"]).read_text())
    assert report["source_unchanged_during_assessment"] is False
    assert report["evidence_consistency"] == "rejected"
    assert "source_changed_during_assessment" in report["blockers"]


def test_dirty_tree_and_null_commit_cannot_supply_cloud_evidence(
    inputs: tuple[Path, Path, Path, dict[str, Any], dict[str, Any]],
) -> None:
    (inputs[0] / "app.py").write_text("print('uncommitted candidate')\n")
    source = source_snapshot(inputs[0])
    assert source["commit"] is None
    for envelope in inputs[3:]:
        envelope["context"]["source_tree_sha256"] = source["tree_sha256"]
        envelope["context"]["source_commit"] = None
    report = rewrite(inputs)
    assert report["evidence_consistency"] == "rejected"
    assert report["caller_reported_smoke_result"] == "not_run"
    assert candidate.assess(inputs[0], None, None, now=NOW)["source_commit"] is None
