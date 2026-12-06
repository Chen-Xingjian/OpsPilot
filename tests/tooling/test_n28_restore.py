"""Restore preflights, once-owned cleanup and truthful recovery boundaries."""

import hashlib
import json
import math
import stat
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.db import local
from app.db import restore_lab as restore


def archive(path: Path, content: bytes = b"PGDMP" + b"x" * 2048) -> restore.OwnedFile:
    owned = restore.OwnedFile.create(path)
    owned.path.write_bytes(content)
    return owned


def test_output_requires_fresh_immediate_owned_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(restore, "ROOT", tmp_path)
    (tmp_path / "qa").mkdir()
    destination = restore.output_directory(tmp_path / "qa/n28-restore-first")
    marker = destination / "preserve"
    marker.write_text("original")
    assert stat.S_IMODE(destination.stat().st_mode) == 0o700
    with pytest.raises(FileExistsError):
        restore.output_directory(destination)
    assert marker.read_text() == "original"
    with pytest.raises(ValueError):
        restore.output_directory(tmp_path / "qa/wrong")
    with pytest.raises(ValueError):
        restore.output_directory(tmp_path / "n28-restore-outside")
    link = tmp_path / "qa/n28-restore-link"
    link.symlink_to(destination, target_is_directory=True)
    with pytest.raises(ValueError):
        restore.output_directory(link)


def test_private_archive_identity_and_truncation_preserve_original(
    tmp_path: Path,
) -> None:
    original = archive(tmp_path / "original.dump")
    facts = original.facts()
    assert stat.S_IMODE(original.path.stat().st_mode) == 0o600
    damaged = restore.OwnedFile.create(tmp_path / "damaged.dump")
    result = restore.corrupt(original, damaged)
    assert result["bytes"] == facts["bytes"] - 128
    assert damaged.path.read_bytes() == original.path.read_bytes()[:-128]
    assert original.facts() == facts
    damaged.remove()
    original.remove()
    assert not original.path.exists() and not damaged.path.exists()


@pytest.mark.parametrize("replacement", ["file", "symlink"])
def test_archive_cleanup_refuses_replaced_inode(
    tmp_path: Path, replacement: str
) -> None:
    owned = archive(tmp_path / "owned.dump")
    unrelated = tmp_path / "unrelated"
    unrelated.write_text("retain")
    owned.path.rename(tmp_path / "original-inode")
    if replacement == "file":
        owned.path.write_text("replacement")
    else:
        owned.path.symlink_to(unrelated)
    with pytest.raises(ValueError, match="ownership"):
        owned.remove()
    assert unrelated.read_text() == "retain" and owned.path.exists()


def target(scope: str = "n28-restore") -> local.LocalDatabase:
    return local.LocalDatabase(
        "a" * 64,
        "postgresql+psycopg://unused",
        "PostgreSQL18",
        local.LocalDocker("unix:///test.sock", {"PATH": "/usr/bin"}),
        "owner",
        scope,
    )


def test_database_role_mismatch_refuses_before_docker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> str:
        pytest.fail("Wrong purpose must not call Docker")

    monkeypatch.setattr(local.LocalDocker, "run", forbidden)
    with pytest.raises(ValueError, match="purpose"):
        restore.verify_database(target(), "n28-source")


def test_database_owner_change_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        local.LocalDocker,
        "run",
        lambda *a, **k: json.dumps(
            {
                "opspilot.scope": "n28-restore",
                "opspilot.owner": "other",
            }
        ),
    )
    with pytest.raises(ValueError, match="ownership"):
        restore.verify_database(target(), "n28-restore")


def test_restore_refuses_changed_backup_before_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owned = archive(tmp_path / "backup")
    original = owned.facts()["sha256"]
    owned.path.write_bytes(b"changed")
    monkeypatch.setattr(restore, "verify_database", lambda *args: None)

    def forbidden(*args: Any, **kwargs: Any) -> dict[str, Any]:
        pytest.fail("Changed archive must not reach target or restore command")

    monkeypatch.setattr(restore, "checked_empty", forbidden)
    monkeypatch.setattr(restore, "tool_command", forbidden)
    with pytest.raises(ValueError, match="fingerprint"):
        restore.restore(target(), owned, original, {}, expected_failure=False)


def test_nonempty_target_is_never_cleaned_or_restored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owned = archive(tmp_path / "backup")
    monkeypatch.setattr(restore, "verify_database", lambda *args: None)

    def not_empty(*args: Any) -> dict[str, Any]:
        raise ValueError("Restore target is not empty")

    monkeypatch.setattr(restore, "checked_empty", not_empty)
    monkeypatch.setattr(
        restore, "tool_command", lambda *a, **k: pytest.fail("No restore")
    )
    with pytest.raises(ValueError, match="not empty"):
        restore.restore(
            target(), owned, owned.facts()["sha256"], {}, expected_failure=False
        )


@pytest.mark.parametrize("expected_failure,exit_code", [(True, 1), (False, 0)])
def test_restore_uses_single_transaction_and_retains_original_attempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    expected_failure: bool,
    exit_code: int,
) -> None:
    owned = archive(tmp_path / "backup")
    calls: list[list[str]] = []
    empty_checks: list[bool] = []
    monkeypatch.setattr(restore, "verify_database", lambda *args: None)

    def empty(*args: Any) -> dict[str, Any]:
        empty_checks.append(True)
        return {"tables": 0, "routines": 0}

    monkeypatch.setattr(restore, "checked_empty", empty)

    def tool(
        db: local.LocalDatabase, arguments: list[str], **kwargs: Any
    ) -> dict[str, Any]:
        assert kwargs["stdin"].read() == owned.path.read_bytes()
        calls.append(arguments)
        return {"exit_code": exit_code, "stderr_sha256": "original"}

    monkeypatch.setattr(restore, "tool_command", tool)
    report: dict[str, Any] = {}
    restore.restore(
        target(),
        owned,
        owned.facts()["sha256"],
        report,
        expected_failure=expected_failure,
    )
    assert len(calls) == 1 and "--single-transaction" in calls[0]
    assert "--exit-on-error" in calls[0] and "--no-owner" in calls[0]
    assert not {
        "--jobs",
        "--clean",
        "--create",
        "--no-privileges",
        "--no-acl",
        "-x",
    }.intersection(calls[0])
    assert len(empty_checks) == (2 if expected_failure else 1)
    assert report["command"]["stderr_sha256"] == "original"


def test_failed_restore_with_partial_objects_cannot_pass(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owned = archive(tmp_path / "backup")
    monkeypatch.setattr(restore, "verify_database", lambda *args: None)
    monkeypatch.setattr(restore, "tool_command", lambda *a, **k: {"exit_code": 1})
    count = 0

    def empty(*args: Any) -> dict[str, Any]:
        nonlocal count
        count += 1
        if count == 2:
            raise ValueError("Restore target is not empty")
        return {"tables": 0}

    monkeypatch.setattr(restore, "checked_empty", empty)
    report: dict[str, Any] = {}
    with pytest.raises(ValueError, match="not empty"):
        restore.restore(
            target(), owned, owned.facts()["sha256"], report, expected_failure=True
        )
    assert report["command"]["exit_code"] == 1 and "status" not in report


def test_tool_is_pinned_and_diagnostics_never_include_rows_or_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stderr = (
        b'pg_restore: creating TABLE "public.orders"\n'
        b'pg_restore: processing data for table "public.orders"\n'
        b"pg_restore: error: could not read from input file: end of file\n"
        b"secret-row-value\n"
    )

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        assert command[:5] == ["docker", "--host", "unix:///test.sock", "exec", "-i"]
        assert kwargs["env"] == {"PATH": "/usr/bin"}
        return subprocess.CompletedProcess(command, 1, b"", stderr)

    monkeypatch.setattr(subprocess, "run", run)
    result = restore.tool_command(target(), ["pg_restore", "--single-transaction"])
    assert result["stderr_sha256"] == hashlib.sha256(stderr).hexdigest()
    assert result["duration_seconds"] >= 0
    assert result["started_at"] <= result["finished_at"]
    assert len(result["table_progress"]) == 2
    assert "secret-row-value" not in json.dumps(result)


def test_original_recovery_thresholds_and_clock_ordering() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    exact = restore.recovery_metrics(start, start + timedelta(hours=24), 3600)
    assert exact["rpo_target_met"] and exact["rto_target_met"]
    over = restore.recovery_metrics(start, start + timedelta(hours=24, seconds=1), 3601)
    assert not over["rpo_target_met"] and not over["rto_target_met"]
    for elapsed in (-1.0, math.inf, math.nan):
        with pytest.raises(ValueError):
            restore.recovery_metrics(start, start, elapsed)
    with pytest.raises(ValueError):
        restore.recovery_metrics(start, start - timedelta(seconds=1), 1)
    with pytest.raises(ValueError):
        restore.recovery_metrics(start.replace(tzinfo=None), start, 1)


def test_unknown_database_scope_rejects_before_reserving(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local.LocalDocker, "resolve", lambda: pytest.fail("No Docker"))
    with pytest.raises(ValueError, match="scope"), local.database(scope="shared"):
        pytest.fail("Unknown scope must fail")


def test_inventory_retains_partial_creation_and_does_not_delete_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inv = restore.Inventory()
    inv.reserve("owned-name", "owner", target().docker)
    calls: list[tuple[str, ...]] = []

    def command(self: local.LocalDocker, *args: str, **kwargs: Any) -> str:
        calls.append(args)
        return "container-id" if args[0] == "container" else "other-owner"

    monkeypatch.setattr(local.LocalDocker, "run", command)
    assert inv.removed() == [
        {"name": "owned-name", "removed": False, "remaining_ownership_matches": False}
    ]
    assert all(args[0] != "rm" for args in calls)


def test_main_cleans_tracked_backup_and_records_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(restore, "ROOT", tmp_path)
    (tmp_path / "qa").mkdir()
    output = tmp_path / "qa/n28-restore-failure"
    monkeypatch.setattr("sys.argv", ["restore", "--output", str(output)])
    monkeypatch.setattr(
        restore, "source_snapshot", lambda *a: {"tree_sha256": "frozen"}
    )

    def fail(
        path: Path,
        report: dict[str, Any],
        files: list[restore.OwnedFile],
        inventory: restore.Inventory,
    ) -> None:
        files.append(archive(path / "owned.dump"))
        raise RuntimeError("private-dsn-must-not-escape")

    monkeypatch.setattr(restore, "exercise", fail)
    assert restore.main() == 1
    saved = json.loads((output / "summary.json").read_text())
    assert saved["failure_type"] == "RuntimeError" and saved["status"] == "failed"
    assert saved["cleanup"]["all_removed"] and not (output / "owned.dump").exists()
    assert "private-dsn" not in json.dumps(saved)
    before = (output / "summary.json").read_bytes()
    assert restore.main() == 3
    assert (output / "summary.json").read_bytes() == before


@pytest.mark.parametrize(
    "scope,prefix",
    [("n07-disposable", "opspilot-n07-"), ("n28-source", "opspilot-n28-source-")],
)
def test_database_reservation_precedes_uncertain_creation_and_preserves_default(
    monkeypatch: pytest.MonkeyPatch,
    scope: str,
    prefix: str,
) -> None:
    reserved: list[tuple[str, str, local.LocalDocker]] = []
    docker = target().docker
    monkeypatch.setattr(local.LocalDocker, "resolve", lambda: docker)

    def command(self: local.LocalDocker, *args: str, **kwargs: Any) -> str:
        if args[0] == "run":
            assert len(reserved) == 1
            name, owner, pinned = reserved[0]
            assert name.startswith(prefix) and pinned is docker
            assert "opspilot.scope=" + scope in args
            assert "opspilot.owner=" + owner in args
            raise subprocess.TimeoutExpired(["docker"], 240)
        assert args[:2] == ("container", "ls")
        return ""

    monkeypatch.setattr(local.LocalDocker, "run", command)

    def reserve(name: str, owner: str, pinned: local.LocalDocker) -> None:
        reserved.append((name, owner, pinned))

    with (
        pytest.raises(subprocess.TimeoutExpired),
        local.database(scope=scope, on_reserved=reserve),
    ):
        pytest.fail("Uncertain creation cannot yield a usable database")
    assert len(reserved) == 1


def test_dump_preserves_database_acl_statements(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owned = restore.OwnedFile.create(tmp_path / "backup.dump")
    monkeypatch.setattr(restore, "verify_database", lambda *args: None)
    calls: list[list[str]] = []

    def tool(
        db: local.LocalDatabase, arguments: list[str], **kwargs: Any
    ) -> dict[str, Any]:
        calls.append(arguments)
        kwargs["stdout"].write(b"PGDMPsynthetic-archive")
        return {"exit_code": 0}

    monkeypatch.setattr(restore, "tool_command", tool)
    record: dict[str, Any] = {}
    restore.dump(target("n28-source"), owned, record)
    assert len(calls) == 1 and calls[0][0] == "pg_dump"
    assert not {"--no-privileges", "--no-acl", "-x"}.intersection(calls[0])
    assert record["sha256"] == owned.facts()["sha256"]
