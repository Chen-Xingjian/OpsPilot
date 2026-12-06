"""Owned output, isolated fault routes and verified original-operation recovery."""

import asyncio
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.local import LocalDatabase, LocalDocker
from app.main import create_app
from app.observability import lab

ORIGIN = "https://127.0.0.1:10043"


@pytest.fixture
def rehearsal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[lab.Rehearsal]:
    def snapshot(_: Path) -> dict[str, Any]:
        return {"tree_sha256": "a" * 64}

    monkeypatch.setattr(lab, "source_snapshot", snapshot)
    state = lab.Rehearsal(
        ORIGIN, tmp_path, "postgresql+psycopg://127.0.0.1:5432/opspilot_n07_test"
    )
    try:
        yield state
    finally:
        state.telemetry.close()


def test_output_is_exclusive_private_and_rejects_unowned_locations(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    qa = root / "qa"
    qa.mkdir()
    monkeypatch.setattr(lab, "ROOT", root)
    target = qa / "n23-observability-first"
    assert lab.output_path(target, fresh=True) == target
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    with pytest.raises(FileExistsError):
        lab.output_path(target, fresh=True)
    for unowned in (
        root / "n23-observability-outside",
        qa / "other-node",
        target / "n23-observability-nested",
    ):
        with pytest.raises(ValueError, match="immediate owned"):
            lab.output_path(unowned, fresh=True)
    assert lab.output_path(target, fresh=False) == target
    with pytest.raises(ValueError, match="missing"):
        lab.output_path(qa / "n23-observability-missing", fresh=False)


def test_symlink_and_existing_evidence_cannot_be_overwritten(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / "qa").mkdir()
    monkeypatch.setattr(lab, "ROOT", root)
    external = tmp_path / "external"
    external.mkdir()
    linked = root / "qa" / "n23-observability-linked"
    linked.symlink_to(external, target_is_directory=True)
    with pytest.raises(ValueError, match="immediate owned"):
        lab.output_path(linked, fresh=False)
    evidence = external / "prior.json"
    lab.write_new(evidence, {"first_failure": True})
    assert stat.S_IMODE(evidence.stat().st_mode) == 0o600
    original = evidence.read_bytes()
    with pytest.raises(FileExistsError):
        lab.write_new(evidence, {"first_failure": False})
    alias = tmp_path / "alias.json"
    alias.symlink_to(evidence)
    with pytest.raises(FileExistsError):
        lab.write_new(alias, {"first_failure": False})
    assert evidence.read_bytes() == original


def test_normal_application_never_installs_laboratory_fault_routes(
    rehearsal: lab.Rehearsal,
) -> None:
    with TestClient(create_app(Settings(), telemetry=rehearsal.telemetry)) as client:
        assert client.get("/api/health").status_code == 200
        for route in ("/__lab/snapshot", "/__lab/observability"):
            assert client.get(route).status_code == 404
        for name in (
            "backend-timeout",
            "backend-recover",
            "model-recover",
            "recover",
            "worker-once",
        ):
            assert client.post("/api/__lab/" + name).status_code == 404


def test_fault_controls_require_exact_origin_and_no_query(
    rehearsal: lab.Rehearsal,
) -> None:
    application = create_app(Settings(), telemetry=rehearsal.telemetry)
    lab.install_rehearsal(application, rehearsal)
    with TestClient(application, base_url=ORIGIN) as client:
        for headers, query in (
            ({}, ""),
            ({"origin": "https://unapproved.invalid"}, ""),
            ({"origin": ORIGIN}, "?extra=1"),
        ):
            for name in ("backend-recover", "model-recover", "worker-once"):
                assert (
                    client.post(
                        "/api/__lab/" + name + query, headers=headers
                    ).status_code
                    == 403
                )
        assert not rehearsal.backend_recovered
        assert rehearsal.generator.timeout
        assert rehearsal.worker_executions == 0


def test_recovery_requires_successful_original_operation_with_real_sdk_identity(
    rehearsal: lab.Rehearsal,
) -> None:
    application = create_app(Settings(), telemetry=rehearsal.telemetry)
    lab.install_rehearsal(application, rehearsal)
    with TestClient(application, base_url=ORIGIN) as client:
        for _ in range(2):
            assert (
                client.post(
                    "/api/__lab/backend-timeout", headers={"origin": ORIGIN}
                ).status_code
                == 504
            )
        assert rehearsal.telemetry.drain()
        assert rehearsal.alerts.snapshot()["incidents"][0]["state"] == "firing"
        healthy = client.get("/api/health")
        unrelated = client.post(
            "/api/__lab/recover",
            params={"kind": "http", "trace_id": healthy.headers["x-opspilot-trace-id"]},
            headers={"origin": ORIGIN},
        )
        assert unrelated.json()["verified_recovery"] is False
        fabricated = client.post(
            "/api/__lab/recover",
            params={"kind": "http", "trace_id": "f" * 32},
            headers={"origin": ORIGIN},
        )
        assert fabricated.json()["verified_recovery"] is False
        assert (
            client.post(
                "/api/__lab/backend-recover", headers={"origin": ORIGIN}
            ).status_code
            == 200
        )
        original = client.post("/api/__lab/backend-timeout", headers={"origin": ORIGIN})
        assert original.status_code == 200
        verified = client.post(
            "/api/__lab/recover",
            params={
                "kind": "http",
                "trace_id": original.headers["x-opspilot-trace-id"],
            },
            headers={"origin": ORIGIN},
        )
        assert verified.json()["verified_recovery"] is True
        receipt = rehearsal.alerts.snapshot()["receipts"][-1]["notification"]
        assert receipt["state"] == "recovered"
        assert (
            receipt["correlation"]["request_id"]
            == original.headers["x-opspilot-request-id"]
        )


def test_worker_deadline_kills_child_and_exhausted_budget_cannot_spawn(
    monkeypatch: pytest.MonkeyPatch,
    rehearsal: lab.Rehearsal,
) -> None:
    created = 0

    class Child:
        returncode: int | None = None
        killed = 0

        def __init__(self) -> None:
            self.exited = asyncio.Event()

        async def wait(self) -> int:
            await self.exited.wait()
            return -9

        def kill(self) -> None:
            self.killed += 1
            self.returncode = -9
            self.exited.set()

    child: Child | None = None

    async def spawn(*args: Any, **kwargs: Any) -> Child:
        nonlocal created, child
        created += 1
        assert "AWS_SECRET_ACCESS_KEY" not in kwargs["env"]
        assert kwargs["env"]["LANGSMITH_TRACING"] == "false"
        assert kwargs["stdin"] == asyncio.subprocess.DEVNULL
        child = Child()
        return child

    original_wait_for = asyncio.wait_for

    async def short_wait(awaitable: Any, timeout: float) -> Any:
        return await original_wait_for(awaitable, timeout=0.01)

    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "PRIVATE_CANARY")
    monkeypatch.setattr("app.observability.lab.asyncio.create_subprocess_exec", spawn)
    monkeypatch.setattr("app.observability.lab.asyncio.wait_for", short_wait)
    with pytest.raises(TimeoutError):
        asyncio.run(rehearsal.worker())
    assert child is not None and child.killed == 1 and child.returncode == -9
    assert rehearsal.worker_executions == 1
    rehearsal.worker_executions = 8
    with pytest.raises(ValueError, match="budget is exhausted"):
        asyncio.run(rehearsal.worker())
    assert created == 1


def test_cleanup_confirmation_requires_both_owned_resources_absent(
    tmp_path: Path,
) -> None:
    docker = Mock(spec=LocalDocker)
    local = LocalDatabase(
        "a" * 64,
        "postgresql+psycopg://127.0.0.1:5432/opspilot_n07_test",
        "synthetic",
        docker,
    )
    certificate_directory = tmp_path / "certificates"
    certificate_directory.mkdir()
    docker.run.return_value = ""
    assert not lab.cleanup_confirmed(local, str(certificate_directory))
    docker.run.assert_not_called()
    certificate_directory.rmdir()
    docker.run.return_value = "a" * 64
    assert not lab.cleanup_confirmed(local, str(certificate_directory))
    docker.run.return_value = ""
    assert lab.cleanup_confirmed(local, str(certificate_directory))
    docker.run.assert_called_with(
        "container", "ls", "--all", "--filter", "id=" + "a" * 64, "--quiet"
    )
    docker.run.side_effect = OSError("unavailable local engine")
    assert not lab.cleanup_confirmed(local, str(certificate_directory))
    assert not lab.cleanup_confirmed(None, str(certificate_directory))
