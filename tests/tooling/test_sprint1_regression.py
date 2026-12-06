"""Falsify the regression runner's evidence, isolation and output boundaries."""

import copy
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from scripts import sprint1_regression as runner


def report(node: str = "test") -> dict[str, Any]:
    return {
        "collected": [node],
        "collection_errors": [],
        "exitstatus": 0,
        "reports": [
            {"nodeid": node, "when": phase, "outcome": "passed", "wasxfail": None}
            for phase in ("setup", "call", "teardown")
        ],
    }


def browser_report() -> dict[str, Any]:
    return {
        "errors": [],
        "suites": [
            {
                "specs": [
                    {
                        "title": "business case",
                        "tests": [
                            {
                                "expectedStatus": "passed",
                                "status": "expected",
                                "results": [
                                    {"status": "passed", "retry": 0, "errors": []}
                                ],
                            }
                        ],
                    }
                ]
            }
        ],
    }


def test_output_preserves_prior_attempt_and_rejects_escape(tmp_path: Path) -> None:
    first = runner.create_output(tmp_path, Path("qa/attempt"))
    (first / "failure.json").write_text("first failure")
    with pytest.raises(FileExistsError):
        runner.create_output(tmp_path, Path("qa/attempt"))
    assert (first / "failure.json").read_text() == "first failure"
    with pytest.raises(ValueError, match="permitted"):
        runner.create_output(tmp_path, Path("qa/../source"))
    with pytest.raises(ValueError, match="permitted"):
        runner.create_output(tmp_path, Path("qa"))


def test_output_rejects_symlink_aliases(tmp_path: Path) -> None:
    (tmp_path / "qa").mkdir()
    (tmp_path / "outside").mkdir()
    (tmp_path / "qa/link").symlink_to(tmp_path / "outside", target_is_directory=True)
    with pytest.raises(ValueError, match="Symlink"):
        runner.create_output(tmp_path, Path("qa/link/attempt"))
    assert list((tmp_path / "outside").iterdir()) == []


def test_automatic_outputs_are_unique_and_json_is_exclusive(tmp_path: Path) -> None:
    first = runner.create_output(tmp_path)
    second = runner.create_output(tmp_path)
    assert first != second
    runner.write_json(first / "result.json", {"result": "failed"})
    with pytest.raises(FileExistsError):
        runner.write_json(first / "result.json", {"result": "passed"})
    assert json.loads((first / "result.json").read_text()) == {"result": "failed"}


def test_actual_matrix_is_explicit_and_has_falsifiable_risks() -> None:
    matrix, selectors, titles = runner.load_matrix(runner.ROOT)
    assert len(matrix["cases"]) == 12
    assert len(selectors) == 39
    assert len(titles) == 16
    assert runner.MUTATION_SELECTOR in selectors
    assert {"normal", "unknown", "authorization", "timeout"} <= {
        case["category"] for case in matrix["cases"]
    }
    assert all(case["coverage_limitation"] for case in matrix["cases"])


def test_current_project_inputs_can_be_frozen_without_optional_assets() -> None:
    manifest = runner.source_manifest(runner.ROOT)
    assert manifest[str(runner.MATRIX)] == runner.digest(
        (runner.ROOT / runner.MATRIX).read_bytes()
    )
    assert manifest[str(runner.MUTATION_FILE)] == runner.digest(
        (runner.ROOT / runner.MUTATION_FILE).read_bytes()
    )
    assert not any("sealed" in path.split("/") for path in manifest)


def test_missing_optional_directory_is_recorded_and_new_inputs_change_freeze(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "SOURCE_DIRECTORIES", ("backend/app",))
    monkeypatch.setattr(runner, "SOURCE_FILES", ())
    (tmp_path / "backend/app").mkdir(parents=True)
    (tmp_path / "frontend").mkdir()
    before = runner.source_manifest(tmp_path)
    state = runner.optional_directories(tmp_path)
    assert state == {"frontend/public": False}
    assert not (tmp_path / "frontend/public").exists()
    (tmp_path / "frontend/public").mkdir()
    assert runner.optional_directories(tmp_path) != state
    (tmp_path / "frontend/public/icon.svg").write_text("<svg/>")
    assert runner.source_manifest(tmp_path) != before
    (tmp_path / "backend/app").rmdir()
    with pytest.raises(ValueError, match="Required source directory"):
        runner.source_manifest(tmp_path)


@pytest.mark.parametrize("defect", ["empty", "duplicate", "path", "oracle"])
def test_matrix_rejects_missing_or_unsafe_requirements(
    tmp_path: Path, defect: str
) -> None:
    matrix = json.loads((runner.ROOT / runner.MATRIX).read_text())
    if defect == "empty":
        matrix["cases"] = []
    elif defect == "duplicate":
        matrix["cases"][1]["id"] = matrix["cases"][0]["id"]
    elif defect == "path":
        matrix["cases"][0]["pytest_selectors"] = ["../../sealed.py::test_secret"]
    else:
        matrix["cases"][0]["oracle"] = ""
    destination = tmp_path / runner.MATRIX
    destination.parent.mkdir(parents=True)
    destination.write_text(json.dumps(matrix))
    with pytest.raises(ValueError):
        runner.load_matrix(tmp_path)


def test_exact_pytest_pass_records_the_actual_instance() -> None:
    assert runner.validate_pytest(report(), ["test"]) == {"test": "passed"}


@pytest.mark.parametrize("deliberate_denial_failure", [False, True])
def test_plugin_registers_and_captures_actual_pass_or_denial_failure(
    tmp_path: Path, deliberate_denial_failure: bool
) -> None:
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "test_plugin.py").write_text(
        (
            "import pytest\nfrom app.authz.service import AuthzError\n"
            "def test_plugin_registration():\n"
            "    with pytest.raises(AuthzError):\n        pass\n"
        )
        if deliberate_denial_failure
        else "def test_plugin_registration():\n    assert 2 + 2 == 4\n"
    )
    destination = tmp_path / "result.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "sprint1_regression",
            "-p",
            "no:cacheprovider",
            "-c",
            "pytest.ini",
            "-q",
            "--tb=short",
            "test_plugin.py::test_plugin_registration",
        ],
        cwd=tmp_path,
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join(
                [str(runner.ROOT / "scripts"), str(runner.ROOT / "backend")]
            ),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PYTEST_ADDOPTS": "",
            "PYTEST_PLUGINS": "",
            "OPSPILOT_SPRINT1_REPORT": str(destination),
        },
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == (1 if deliberate_denial_failure else 0), (
        result.stdout + result.stderr
    )
    actual = json.loads(destination.read_text())
    assert runner.validate_pytest(
        actual,
        ["test_plugin.py::test_plugin_registration"],
        expected_defect=deliberate_denial_failure,
    ) == {
        "test_plugin.py::test_plugin_registration": (
            "expected_behavior_defect_detected"
            if deliberate_denial_failure
            else "passed"
        )
    }
    if deliberate_denial_failure:
        assert actual["authorization_module"]["path"] == str(
            runner.ROOT / runner.MUTATION_FILE
        )
    else:
        assert actual["authorization_module"] is None


@pytest.mark.parametrize(
    "defect",
    [
        "empty",
        "missing",
        "extra",
        "skip",
        "xfail",
        "empty_xfail",
        "retry",
        "setup",
        "collect",
        "exit",
    ],
)
def test_pytest_cannot_pass_incomplete_or_retried_evidence(defect: str) -> None:
    value = report()
    if defect == "empty":
        value["collected"] = []
        value["reports"] = []
    elif defect == "missing":
        value["reports"].pop()
    elif defect == "extra":
        value["reports"].append({"nodeid": "unplanned"})
    elif defect == "skip":
        value["reports"][1]["outcome"] = "skipped"
    elif defect == "xfail":
        value["reports"][1]["wasxfail"] = "temporarily ignored"
    elif defect == "empty_xfail":
        value["reports"][1]["wasxfail"] = ""
    elif defect == "retry":
        value["reports"].append(copy.deepcopy(value["reports"][1]))
    elif defect == "setup":
        value["reports"][0]["outcome"] = "failed"
    elif defect == "collect":
        value["collection_errors"] = ["import failed"]
    else:
        value["exitstatus"] = 5
    with pytest.raises(ValueError):
        runner.validate_pytest(value, ["test"])


def test_mutation_needs_the_intended_denial_assertion() -> None:
    value = report(runner.MUTATION_SELECTOR)
    value["exitstatus"] = 1
    value["reports"][1].update(
        outcome="failed",
        failure="E   Failed: DID NOT RAISE AuthzError",
    )
    assert runner.validate_pytest(
        value, [runner.MUTATION_SELECTOR], expected_defect=True
    ) == {runner.MUTATION_SELECTOR: "expected_behavior_defect_detected"}
    value["reports"][1]["failure"] = "AssertionError: some unrelated failure"
    with pytest.raises(ValueError, match="intended"):
        runner.validate_pytest(value, [runner.MUTATION_SELECTOR], expected_defect=True)


def test_browser_requires_exact_successful_titles() -> None:
    assert runner.validate_browser(browser_report(), ["business case"]) == {
        "business case": "passed"
    }


@pytest.mark.parametrize(
    "defect", ["missing", "extra", "skip", "retry", "error", "xfail", "duplicate"]
)
def test_browser_cannot_hide_skipped_retried_or_unplanned_tests(defect: str) -> None:
    value = browser_report()
    spec = value["suites"][0]["specs"][0]
    test = spec["tests"][0]
    if defect == "missing":
        value["suites"] = []
    elif defect == "extra":
        spec["title"] = "unexpected"
    elif defect == "skip":
        test["results"][0]["status"] = "skipped"
    elif defect == "retry":
        test["results"].insert(0, {"status": "failed", "retry": 0})
        test["results"][1]["retry"] = 1
    elif defect == "error":
        value["errors"] = ["web server failed"]
    elif defect == "xfail":
        test["expectedStatus"] = "failed"
    else:
        value["suites"][0]["specs"].append(copy.deepcopy(spec))
    with pytest.raises(ValueError):
        runner.validate_browser(value, ["business case"])


def test_database_credentials_are_redacted_from_diagnostics() -> None:
    secret = secrets.token_urlsafe(24)
    url = f"postgresql+psycopg://postgres:{secret}@127.0.0.1:5432/opspilot_n07_test"
    message = runner.sanitized(
        f"Connection failed: {url}; password={secret}",
        {"OPSPILOT_TEST_DATABASE_URL": url},
    )
    assert secret not in message and url not in message
    assert "<owned-local-database>" in message


@pytest.mark.parametrize(
    "diagnostic",
    [
        "[WebServer] Cleanup failed for disposable database temporary-owned-name",
        "[WebServer] Local workbench failed (RuntimeError).",
    ],
)
def test_successful_browser_exit_cannot_hide_server_cleanup_failures(
    diagnostic: str,
) -> None:
    with pytest.raises(ValueError, match="cleanup or lifecycle"):
        runner.validate_browser_cleanup("16 passed\n" + diagnostic)


def test_normal_browser_termination_notice_is_not_a_failure() -> None:
    runner.validate_browser_cleanup(
        "Local workbench stopped. Check any cleanup warning above.\n16 passed"
    )


def test_sigterm_stops_owned_child_and_records_interruption(tmp_path: Path) -> None:
    child_pid = tmp_path / "child.pid"
    child_code = (
        "import os,pathlib,time; "
        f"pathlib.Path({str(child_pid)!r}).write_text(str(os.getpid())); "
        "time.sleep(300)"
    )
    parent_code = (
        "import os,pathlib,signal,sys; from scripts import sprint1_regression as r; "
        "signal.signal(signal.SIGTERM, r.interruption_handler); "
        f"r.execute([sys.executable,'-c',{child_code!r}], "
        f"cwd=pathlib.Path({str(tmp_path)!r}), environment=dict(os.environ), "
        f"output=pathlib.Path({str(tmp_path)!r}), name='interrupted')"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code],
        cwd=runner.ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    pid: int | None = None
    try:
        deadline = time.monotonic() + 10
        while not child_pid.exists() and time.monotonic() < deadline:
            assert parent.poll() is None
            time.sleep(0.05)
        assert child_pid.exists(), "Owned child did not start"
        pid = int(child_pid.read_text())
        parent.send_signal(signal.SIGTERM)
        assert parent.wait(timeout=10) != 0
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        evidence = json.loads((tmp_path / "interrupted-command.json").read_text())
        assert evidence["interrupted"] is True
        assert evidence["timed_out"] is False
        assert evidence["returncode"] == -signal.SIGTERM
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)
        if pid:
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize("leader_exit", ["ignore_term", "zero_exit"])
def test_detached_stdout_holder_cannot_block_final_timeout_evidence(
    tmp_path: Path, leader_exit: str
) -> None:
    """An actual detached child holds EOF; only its known test PID is cleaned up."""
    leader_pid = tmp_path / "leader.pid"
    descendant_pid = tmp_path / "descendant.pid"
    credential = secrets.token_urlsafe(24)
    url = f"postgresql://test:{credential}@127.0.0.1/opspilot_n07_drain"
    descendant = (
        "import os,pathlib,time; "
        f"pathlib.Path({str(descendant_pid)!r}).write_text(str(os.getpid())); "
        "time.sleep(30)"
    )
    handler = (
        "signal.SIG_IGN" if leader_exit == "ignore_term" else "lambda *a: sys.exit(0)"
    )
    leader = (
        "import os,pathlib,signal,subprocess,sys,time; "
        f"signal.signal(signal.SIGTERM, {handler}); "
        f"pathlib.Path({str(leader_pid)!r}).write_text(str(os.getpid())); "
        f"subprocess.Popen([sys.executable, '-c', {descendant!r}], "
        "start_new_session=True); "
        "print('partial diagnostic ' + os.environ['OPSPILOT_TEST_DATABASE_URL'], "
        "flush=True); sys.stdout.write('unfinished ' + "
        "os.environ['OPSPILOT_TEST_DATABASE_URL'][:35]); "
        "sys.stdout.flush(); time.sleep(30)"
    )
    parent_code = (
        "import os,pathlib,sys; from scripts import sprint1_regression as r; "
        "r.TERMINATE_GRACE_SECONDS=0.1; r.FINAL_DRAIN_SECONDS=0.1; "
        "r.FINAL_REAP_SECONDS=0.1; "
        f"env=dict(os.environ, OPSPILOT_TEST_DATABASE_URL={url!r}); "
        f"r.execute([sys.executable,'-c',{leader!r}], "
        f"cwd=pathlib.Path({str(tmp_path)!r}), environment=env, "
        f"output=pathlib.Path({str(tmp_path)!r}), name='detached', timeout=1)"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code],
        cwd=runner.ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    started = time.monotonic()
    try:
        assert parent.wait(timeout=5) == 0
        assert time.monotonic() - started < 4
        assert descendant_pid.exists()
        # The timeout report is produced before this holder closes the pipe.
        os.kill(int(descendant_pid.read_text()), 0)
        evidence = json.loads((tmp_path / "detached-command.json").read_text())
        assert evidence["timed_out"] is True
        assert evidence["interrupted"] is False
        assert evidence["output_truncated"] is True
        assert evidence["child_reaped"] is True
        assert evidence["returncode"] == (
            -signal.SIGKILL if leader_exit == "ignore_term" else 0
        )
        captured = (tmp_path / "detached.log").read_text()
        assert "partial diagnostic <owned-local-database>" in captured
        assert credential not in captured and url not in captured
        assert "unfinished" not in captured
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)
        for path in (leader_pid, descendant_pid):
            if path.exists():
                with suppress(ProcessLookupError):
                    os.kill(int(path.read_text()), signal.SIGKILL)
