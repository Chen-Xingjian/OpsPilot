"""Local Docker targeting and ownership recovery without running any container."""

import os
import subprocess
from typing import Any

import pytest

from app.db import local

SOCKET = "unix:///test/docker.sock"
CONTAINER = "a" * 64


@pytest.mark.parametrize(
    "remote", ["ssh://shared.example", "tcp://shared.example:2376"]
)
def test_remote_context_cannot_hide_behind_local_host(
    monkeypatch: pytest.MonkeyPatch, remote: str
) -> None:
    monkeypatch.setenv("DOCKER_HOST", SOCKET)
    monkeypatch.setenv("DOCKER_CONTEXT", "remote")
    calls: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        assert command[1:4] == ["context", "inspect", "remote"]
        return subprocess.CompletedProcess(command, 0, remote, "")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError, match="local Unix-socket"), local.database():
        pytest.fail("Remote context must not create a database")
    assert len(calls) == 1


def test_verified_context_stays_pinned_for_commands_and_interactive_shell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOCKER_HOST", "tcp://remote.example:2376")
    monkeypatch.setenv("DOCKER_CONTEXT", "local-context")
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        if command[1] == "context":
            assert command[2:4] == ["inspect", "local-context"]
            return subprocess.CompletedProcess(command, 0, SOCKET, "")
        assert command[1:3] == ["--host", SOCKET]
        assert "DOCKER_CONTEXT" not in kwargs["env"]
        assert "DOCKER_HOST" not in kwargs["env"]
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    docker = local.LocalDocker.resolve()
    monkeypatch.setenv("DOCKER_CONTEXT", "new-remote-context")
    monkeypatch.setenv("DOCKER_HOST", "ssh://new-remote.example")
    docker.run("port", CONTAINER, "5432/tcp")
    docker.run("exec", "-it", CONTAINER, "psql", interactive=True)
    assert len(calls) == 3
    assert calls[-1][1]["capture_output"] is False
    assert calls[-1][1]["timeout"] is None


def test_explicit_host_overrides_default_context_without_context_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", SOCKET)

    def fail(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Explicit host resolution must not inspect the default context")

    monkeypatch.setattr(subprocess, "run", fail)
    assert local.LocalDocker.resolve().endpoint == SOCKET


@pytest.mark.parametrize("failure_kind", ["timeout", "nonzero", "interrupt"])
def test_ambiguous_creation_recovers_only_this_invocation_container(
    monkeypatch: pytest.MonkeyPatch, failure_kind: str
) -> None:
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", SOCKET)
    original_password = os.environ.get("POSTGRES_PASSWORD")
    owner = ""
    name = ""
    removed: list[str] = []
    calls: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonlocal owner, name
        calls.append(command)
        assert command[1:3] == ["--host", SOCKET]
        assert "DOCKER_CONTEXT" not in kwargs["env"]
        args = command[3:]
        if args[0] == "run":
            name = args[args.index("--name") + 1]
            owner = next(
                a.removeprefix("opspilot.owner=")
                for a in args
                if a.startswith("opspilot.owner=")
            )
            # The daemon created the container, but its client response was lost.
            if failure_kind == "timeout":
                raise subprocess.TimeoutExpired(command, 240)
            if failure_kind == "interrupt":
                raise KeyboardInterrupt
            return subprocess.CompletedProcess(command, 1, "", "Lost response")
        if args[:2] == ["container", "ls"]:
            assert f"name=^/{name}$" in args
            return subprocess.CompletedProcess(command, 0, CONTAINER, "")
        if args[0] == "inspect":
            assert args[-1] == CONTAINER
            return subprocess.CompletedProcess(command, 0, owner, "")
        assert args == ["rm", "--force", "--volumes", CONTAINER]
        removed.append(args[-1])
        return subprocess.CompletedProcess(command, 0, CONTAINER, "")

    monkeypatch.setattr(subprocess, "run", run)
    expected = {
        "timeout": subprocess.TimeoutExpired,
        "nonzero": RuntimeError,
        "interrupt": KeyboardInterrupt,
    }[failure_kind]
    with pytest.raises(expected), local.database():
        pytest.fail("Ambiguous create must fail after cleanup")
    assert removed == [CONTAINER]
    assert len(calls) == 4
    assert os.environ.get("POSTGRES_PASSWORD") == original_password


def test_cleanup_never_removes_a_container_with_different_ownership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        if command[3:5] == ["container", "ls"]:
            return subprocess.CompletedProcess(command, 0, CONTAINER, "")
        assert command[3] == "inspect"
        return subprocess.CompletedProcess(command, 0, "another-invocation", "")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError, match="ownership mismatch"):
        local.LocalDocker(SOCKET, {}).remove_owned(
            "opspilot-n07-test", "this-invocation"
        )
    assert len(calls) == 2


def test_failed_cleanup_does_not_mask_original_creation_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", SOCKET)

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if command[3] == "run":
            raise subprocess.TimeoutExpired(command, 240)
        return subprocess.CompletedProcess(command, 1, "", "Docker unavailable")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(subprocess.TimeoutExpired), local.database():
        pytest.fail("Creation must fail")
    assert (
        "Cleanup failed for disposable database opspilot-n07-"
        in capsys.readouterr().err
    )


def test_failed_create_without_container_has_nothing_to_remove(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", SOCKET)
    calls: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        if command[3] == "run":
            return subprocess.CompletedProcess(command, 1, "", "Pull failed")
        assert command[3:5] == ["container", "ls"]
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError), local.database():
        pytest.fail("Creation must fail")
    assert len(calls) == 2
