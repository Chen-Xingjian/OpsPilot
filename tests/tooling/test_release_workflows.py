"""Verify privilege and failure propagation in the actual prepared workflows."""

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def workflow(name: str) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(
        (ROOT / f".github/workflows/{name}.yml").read_text()
    )
    return value


def test_ci_never_exposes_deployment_identity_to_pull_requests() -> None:
    ci = workflow("ci")
    assert set(ci["on"]) == {"pull_request", "push", "workflow_dispatch"}
    assert ci["permissions"] == {"contents": "read"}
    assert ci["on"]["pull_request"] == {}
    assert ci["on"]["push"] == {}
    for job in ci["jobs"].values():
        assert job.get("permissions", {"contents": "read"}) == {"contents": "read"}
        assert job["timeout-minutes"] <= 20
        assert "environment" not in job
        for step in job["steps"]:
            assert not step.get("continue-on-error")
            assert "secrets." not in json.dumps(step)
            assert "aws-actions" not in step.get("uses", "")
            if "uses" in step:
                assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", step["uses"])
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False


def test_image_job_runs_actual_build_and_scan_not_a_fixture() -> None:
    ci = workflow("ci")
    steps = ci["jobs"]["image-checks"]["steps"]
    commands = [step.get("run", "") for step in steps]
    assert any("scripts.setup_container_tools" in command for command in commands)
    assert any("scripts.release_build" in command for command in commands)
    assert not any("|| true" in command for command in commands)


@pytest.mark.parametrize(
    "result", ["failure", "cancelled", "skipped", "timed_out", None]
)
def test_final_required_check_rejects_any_unsuccessful_job(result: str | None) -> None:
    gate = workflow("ci")["jobs"]["required-checks"]
    assert gate["if"] == "${{ always() }}"
    expected = {"app-checks", "release-checks", "image-checks", "infra-checks"}
    assert set(gate["needs"]) == expected
    script = gate["steps"][0]["run"]
    values = {name: {"result": "success"} for name in expected}
    values["image-checks"]["result"] = result  # type: ignore[assignment]
    process = subprocess.run(
        ["/bin/bash", "-e", "-c", script],
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "RESULTS": json.dumps(values)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert process.returncode != 0


def test_final_required_check_accepts_only_all_observed_successes() -> None:
    gate = workflow("ci")["jobs"]["required-checks"]
    values = {name: {"result": "success"} for name in gate["needs"]}
    process = subprocess.run(
        ["/bin/bash", "-e", "-c", gate["steps"][0]["run"]],
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "RESULTS": json.dumps(values)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert process.returncode == 0


def test_manual_preparation_has_no_publishing_privileges_or_untrusted_inputs() -> None:
    release = workflow("release")
    assert set(release["on"]) == {"workflow_dispatch"}
    assert release["on"]["workflow_dispatch"] == {}
    assert release["permissions"] == {"contents": "read"}
    assert release["concurrency"]["cancel-in-progress"] is False
    assert set(release["jobs"]) == {"prepare-candidate"}
    job = release["jobs"]["prepare-candidate"]
    assert job["environment"] == "opspilot-release-candidate"
    content = json.dumps(job)
    for forbidden in (
        "id-token",
        "docker push",
        "aws-actions",
        "pull_request_target",
        "download-artifact",
    ):
        assert forbidden not in content
    assert any("scripts.release_build" in step.get("run", "") for step in job["steps"])


@pytest.mark.parametrize(
    "event,ref,enabled",
    [
        ("pull_request", "refs/heads/main", "true"),
        ("workflow_dispatch", "refs/heads/feature", "true"),
        ("workflow_dispatch", "refs/heads/main", ""),
    ],
)
def test_manual_preparation_rejects_other_contexts(
    event: str, ref: str, enabled: str
) -> None:
    step = workflow("release")["jobs"]["prepare-candidate"]["steps"][0]
    process = subprocess.run(
        ["/bin/bash", "-e", "-c", step["run"]],
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "EVENT_NAME": event,
            "REF": ref,
            "DEFAULT_BRANCH": "main",
            "ENABLED": enabled,
        },
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert process.returncode != 0


def test_infrastructure_job_uses_offline_wrapper_and_unsuppressed_scans() -> None:
    job = workflow("ci")["jobs"]["infra-checks"]
    commands = [step.get("run", "") for step in job["steps"]]
    assert any("scripts.setup_cloud_tools" in command for command in commands)
    assert any("scripts.setup_container_tools" in command for command in commands)
    assert any(
        "cloud-plan-check.sh --output qa/n21-ci" in command for command in commands
    )
    scan = job["steps"][-1]["run"]
    assert "'HIGH,CRITICAL'" in scan
    assert "'--exit-code', '1'" in scan
    assert "state-bootstrap" in scan and "terraform" in scan
    assert "empty.ignore" in scan
    assert "--include-non-failures" in scan
    assert not any("|| true" in command or "--skip" in command for command in commands)
    assert "infra-checks" in workflow("ci")["jobs"]["required-checks"]["needs"]


@pytest.mark.parametrize("scanner_exit,with_report", [(1, True), (2, True), (0, False)])
def test_infrastructure_scan_retains_both_stacks_and_rejects_failure(
    tmp_path: Path, scanner_exit: int, with_report: bool
) -> None:
    root = tmp_path.resolve()
    (root / "qa/n21-ci").mkdir(parents=True)
    binary = root / "qa/n20-tools/bin/trivy"
    binary.parent.mkdir(parents=True)
    binary.write_text(
        "#!/usr/bin/env python3\n"
        "import json, pathlib, sys\n"
        "target = pathlib.Path(sys.argv[sys.argv.index('--output') + 1])\n"
        + (
            "target.write_text(json.dumps({'Results':[{'Target':'synthetic'}]}))\n"
            if with_report
            else ""
        )
        + f"raise SystemExit({scanner_exit})\n"
    )
    binary.chmod(0o700)
    step = workflow("ci")["jobs"]["infra-checks"]["steps"][-1]
    result = subprocess.run(
        ["/bin/bash", "-e", "-c", step["run"]],
        cwd=root,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin"},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode != 0
    summary = json.loads((root / "qa/n21-ci/config-scan-summary.json").read_text())
    assert [record["stack"] for record in summary] == ["state-bootstrap", "terraform"]
    assert all(record["exit_code"] == scanner_exit for record in summary)
    assert all(
        record["report_present_with_results"] is with_report for record in summary
    )
