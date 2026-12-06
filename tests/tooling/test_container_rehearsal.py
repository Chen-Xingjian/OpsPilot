"""Falsify local container-runner evidence and owned-resource boundaries."""

import json
import os
import signal
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

import pytest
from scripts import container_rehearsal as runner

from app.db.local import LocalDocker


def isolated(output: Path) -> runner.Rehearsal:
    """Construct command-only state without resolving Docker or Kubernetes."""
    proof = object.__new__(runner.Rehearsal)
    proof.output = output
    proof.env = dict(os.environ)
    proof.counter = 0
    proof.redactions = []
    proof.children = []
    proof.cluster_started = False
    proof.cluster = "opspilot-n20-isolated-test"
    proof.before_containers = set()
    proof.observations = {}
    proof.freeze = {}
    proof.kubeconfig = output / "owned-kubeconfig"
    return proof


def test_actual_child_failure_cannot_become_success(tmp_path: Path) -> None:
    proof = isolated(tmp_path)
    with pytest.raises(RuntimeError, match="failed"):
        proof.command([sys.executable, "-c", "raise SystemExit(7)"])
    record = json.loads((tmp_path / "001-command.json").read_text())
    assert record["exit_code"] == 7
    assert record["child_reaped"] is True
    assert record["timeout_or_interrupt"] is None


@pytest.mark.parametrize("allow_failure", [False, True])
def test_actual_timeout_stays_failure_even_when_child_exits_zero(
    tmp_path: Path, allow_failure: bool
) -> None:
    proof = isolated(tmp_path)
    code = (
        "import signal,time,sys; "
        "signal.signal(signal.SIGTERM,lambda *_:sys.exit(0)); "
        "print('completed-looking output',flush=True); time.sleep(20)"
    )
    with pytest.raises(RuntimeError, match="did not complete"):
        proof.command(
            [sys.executable, "-c", code], timeout=1, allow_failure=allow_failure
        )
    record = json.loads((tmp_path / "001-command.json").read_text())
    assert record["exit_code"] == 0
    assert record["timeout_or_interrupt"] == "TimeoutExpired"
    assert record["child_reaped"] is True
    assert "completed-looking" in (tmp_path / "001-command.log").read_text()


def test_sensitive_stdin_is_not_recorded_and_output_is_redacted(tmp_path: Path) -> None:
    proof = isolated(tmp_path)
    value = "owned-fixture-password-not-a-live-credential"
    proof.redactions.append(value)
    result = proof.command(
        [sys.executable, "-c", "import sys; print(sys.stdin.read())"], data=value
    )
    assert value in result
    assert all(value not in p.read_text() for p in tmp_path.iterdir())
    record = json.loads((tmp_path / "001-command.json").read_text())
    assert record["stdin_recorded"] is False
    assert "<redacted>" in (tmp_path / "001-command.log").read_text()


def test_detached_output_holder_does_not_erase_timeout_evidence(tmp_path: Path) -> None:
    proof = isolated(tmp_path)
    pid_file = tmp_path / "owned-descendant.pid"
    code = "\n".join(
        [
            "import os,time",
            "from pathlib import Path",
            "pid=os.fork()",
            "if pid==0:",
            "    os.setsid()",
            f"    Path({str(pid_file)!r}).write_text(str(os.getpid()))",
            "    time.sleep(30)",
            "    os._exit(0)",
            "time.sleep(0.1)",
            "print('leader completed',flush=True)",
            "os._exit(0)",
        ]
    )
    try:
        with pytest.raises(RuntimeError, match="did not complete"):
            proof.command([sys.executable, "-c", code], timeout=1)
        record = json.loads((tmp_path / "001-command.json").read_text())
        assert record["timeout_or_interrupt"] == "TimeoutExpired"
        assert record["child_reaped"] is True
    finally:
        if pid_file.exists():
            pid = int(pid_file.read_text())
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


class FakeDocker:
    def __init__(self, replies: list[str]) -> None:
        self.replies = iter(replies)
        self.calls: list[tuple[str, ...]] = []

    def run(self, *args: str) -> str:
        self.calls.append(args)
        return next(self.replies)


def test_cleanup_refuses_cluster_with_preexisting_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proof = isolated(tmp_path)
    proof.cluster_started = True
    proof.before_containers = {"preexisting-container"}
    proof.docker = cast(LocalDocker, FakeDocker(["preexisting-container\n"]))
    mutations: list[list[str]] = []
    monkeypatch.setattr(proof, "command", lambda args, **kwargs: mutations.append(args))
    with pytest.raises(ValueError, match="pre-existing"):
        proof.cleanup()
    assert mutations == []
    assert "cleanup" not in proof.observations


def test_cleanup_detects_owned_cluster_that_survived_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proof = isolated(tmp_path)
    proof.cluster_started = True
    proof.docker = cast(LocalDocker, FakeDocker(["owned-node\n", "owned-node\n"]))
    commands: list[list[str]] = []
    monkeypatch.setattr(proof, "command", lambda args, **kwargs: commands.append(args))
    with pytest.raises(RuntimeError, match="cleanup incomplete"):
        proof.cleanup()
    assert len(commands) == 1
    assert "delete" in commands[0]
    assert proof.cluster in commands[0]
    assert str(proof.kubeconfig) in commands[0]
    assert "cleanup" not in proof.observations


def test_cleanup_missing_baseline_container_cannot_pass(tmp_path: Path) -> None:
    proof = isolated(tmp_path)
    proof.before_containers = {"untouched-owner-service"}
    proof.docker = cast(LocalDocker, FakeDocker([""]))
    with pytest.raises(RuntimeError, match="baseline container"):
        proof.cleanup()
    assert proof.observations["cleanup"]["baseline_containers_preserved"] is False


@pytest.mark.parametrize("target", ["../escape", "outside", "qa/old"])
def test_main_refuses_outside_or_existing_output_without_external_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    (tmp_path / "qa/old").mkdir(parents=True)
    marker = tmp_path / "qa/old/first-result.json"
    marker.write_text("retain original")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["container-lab", "--output", target])
    monkeypatch.setattr(
        runner,
        "Rehearsal",
        lambda *_: pytest.fail("Refused destination must not resolve Docker"),
    )
    with pytest.raises(SystemExit) as error:
        runner.main()
    assert error.value.code == 2
    assert marker.read_text() == "retain original"


def test_main_retains_original_failure_and_failed_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingRun:
        def __init__(self, output: Path) -> None:
            self.output = output
            self.cluster_started = False
            self.redactions = ["synthetic-secret-fixture"]
            self.observations: dict[str, Any] = {"startup": "passed"}
            self.freeze = {"sha256": "fixture-not-a-real-source-version"}

        def run(self) -> None:
            raise ValueError("first fault synthetic-secret-fixture")

        def cleanup(self) -> None:
            raise RuntimeError("later cleanup fault")

    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "Rehearsal", FailingRun)
    monkeypatch.setattr(sys, "argv", ["container-lab", "--output", "qa/new"])
    assert runner.main() == 1
    result = json.loads((tmp_path / "qa/new/summary.json").read_text())
    assert result["status"] == "failed"
    assert result["failure"] == "ValueError: first fault <redacted>"
    assert result["observations"]["cleanup"]["status"] == "failed"
    assert result["owner_acceptance"] is None
    assert result["genuine_human_review"] is None
    assert result["cloud_identity_and_ingress"] == "not_run"


def test_wait_for_does_not_accept_unobserved_readiness() -> None:
    with pytest.raises(TimeoutError, match="never ready"):
        runner.wait_for(lambda: False, "never ready", timeout=0.001)


def test_runner_refuses_optimized_python_without_external_work(tmp_path: Path) -> None:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(
        [str(runner.ROOT), str(runner.ROOT / "backend")]
    )
    result = subprocess.run(
        [
            sys.executable,
            "-O",
            "-m",
            "scripts.container_rehearsal",
            "--output",
            str(tmp_path / "not-in-qa"),
        ],
        cwd=runner.ROOT,
        env=environment,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode != 0
    assert "optimized" in (result.stdout + result.stderr).lower()
    assert not (tmp_path / "not-in-qa").exists()
