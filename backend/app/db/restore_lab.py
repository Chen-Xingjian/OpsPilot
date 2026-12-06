"""Source-bound logical backup, isolated restore and durable task recovery proof."""

import argparse
import hashlib
import json
import math
import os
import re
import signal
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Any, BinaryIO

from scripts.release_gate import source_snapshot
from sqlalchemy import Engine, create_engine, text

from app.db.fixtures import import_fixtures
from app.db.local import IMAGE, LocalDatabase, LocalDocker, database
from app.db.migrate import ROOT, migrate
from app.db.restore_workload import (
    prepare_source,
    record_post_backup_marker,
    resume_restored,
    snapshot,
    verify_restored,
)

type Record = dict[str, Any]
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
RPO_TARGET_SECONDS = 24 * 60 * 60
RTO_TARGET_SECONDS = 60 * 60


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def output_directory(value: Path) -> Path:
    path = value.absolute()
    require(
        path.parent == ROOT / "qa"
        and re.fullmatch(r"n28-restore-[A-Za-z0-9_-]+", path.name) is not None
        and not any(p.is_symlink() for p in (path, *path.parents)),
        "Use a fresh immediate qa/n28-restore-* directory",
    )
    path.mkdir(mode=0o700)
    return path


def write_new(path: Path, value: Any) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


@dataclass(frozen=True)
class OwnedFile:
    """Only delete the regular file inode this invocation actually created."""

    path: Path
    device: int
    inode: int

    @classmethod
    def create(cls, path: Path) -> "OwnedFile":
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            info = os.fstat(stream.fileno())
        return cls(path, info.st_dev, info.st_ino)

    def verify(self) -> None:
        info = self.path.lstat()
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_dev == self.device
            and info.st_ino == self.inode
            and not any(p.is_symlink() for p in self.path.parents),
            "Raw archive ownership changed",
        )

    def facts(self) -> Record:
        self.verify()
        size = self.path.stat().st_size
        require(0 < size <= MAX_ARCHIVE_BYTES, "Raw archive size is outside bounds")
        digest = hashlib.sha256()
        with self.path.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                digest.update(block)
        return {"file": self.path.name, "bytes": size, "sha256": digest.hexdigest()}

    def remove(self) -> None:
        self.verify()
        self.path.unlink()


@dataclass
class Inventory:
    reserved: list[tuple[str, str, LocalDocker]] = field(default_factory=list)

    def reserve(self, name: str, owner: str, docker: LocalDocker) -> None:
        self.reserved.append((name, owner, docker))

    def removed(self) -> list[Record]:
        result = []
        for name, owner, docker in self.reserved:
            remaining = docker.run(
                "container", "ls", "--all", "--filter", f"name=^/{name}$", "--quiet"
            )
            ownership_matches: bool | None = None
            if remaining:
                ownership_matches = (
                    docker.run(
                        "inspect",
                        "--format",
                        '{{index .Config.Labels "opspilot.owner"}}',
                        remaining,
                    )
                    == owner
                )
            result.append(
                {
                    "name": name,
                    "removed": not bool(remaining),
                    "remaining_ownership_matches": ownership_matches,
                }
            )
        return result


def verify_database(local: LocalDatabase, scope: str) -> None:
    require(local.scope == scope and bool(local.owner), "Unbound database purpose")
    actual = json.loads(
        local.docker.run(
            "inspect", "--format", "{{json .Config.Labels}}", local.container
        )
    )
    require(
        actual.get("opspilot.owner") == local.owner
        and actual.get("opspilot.scope") == scope,
        "Database ownership or purpose changed",
    )


def empty_objects(engine: Engine) -> Record:
    """Independently count possible partial restore objects, not just data rows."""
    user_namespace = "n.nspname NOT LIKE 'pg_%' AND n.nspname<>'information_schema'"
    queries = {
        "tables": (
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n "
            f"ON n.oid=c.relnamespace WHERE {user_namespace} "
            "AND c.relkind IN ('r','p','v','m','f')"
        ),
        "routines": (
            "SELECT count(*) FROM pg_proc p JOIN pg_namespace n "
            f"ON n.oid=p.pronamespace WHERE {user_namespace}"
        ),
        "sequences": (
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n "
            f"ON n.oid=c.relnamespace WHERE {user_namespace} AND c.relkind='S'"
        ),
        "extensions": "SELECT count(*) FROM pg_extension WHERE extname<>'plpgsql'",
        "extra_schemas": (
            "SELECT count(*) FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' "
            "AND nspname NOT IN ('public','information_schema')"
        ),
    }
    with engine.connect() as connection:
        return {
            name: int(connection.execute(text(sql)).scalar_one())
            for name, sql in queries.items()
        }


def checked_empty(local: LocalDatabase) -> Record:
    engine = create_engine(local.url, hide_parameters=True)
    try:
        counts = empty_objects(engine)
        require(not any(counts.values()), "Restore target is not empty")
        return counts
    finally:
        engine.dispose()


def tool_command(
    local: LocalDatabase,
    arguments: list[str],
    *,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | int = subprocess.DEVNULL,
) -> Record:
    """Invoke only inside the pinned container; retain bounded safe diagnostics."""
    command = [
        "docker",
        "--host",
        local.docker.endpoint,
        "exec",
        "-i",
        local.container,
        *arguments,
    ]
    started = time.monotonic()
    started_at = datetime.now(UTC).isoformat()
    result = subprocess.run(
        command,
        stdin=stdin,
        stdout=stdout,
        stderr=subprocess.PIPE,
        env=local.docker.environment,
        timeout=240,
        check=False,
    )
    diagnostic = result.stderr.decode(errors="replace")
    # Verbose progress names carry no row values or credentials.
    progress = re.findall(
        r'^pg_restore: (creating TABLE|processing data for table) "([a-zA-Z0-9_.]+)"$',
        diagnostic,
        re.MULTILINE,
    )
    errors = [
        message
        for message in (
            "could not read from input file",
            "unexpected end of file",
            "could not uncompress data",
            "input file does not appear to be a valid archive",
        )
        if message in diagnostic
    ]
    return {
        "tool": arguments[0],
        "started_at": started_at,
        "finished_at": datetime.now(UTC).isoformat(),
        "duration_seconds": time.monotonic() - started,
        "arguments": arguments[1:],
        "exit_code": result.returncode,
        "stderr_bytes": len(result.stderr),
        "stderr_sha256": hashlib.sha256(result.stderr).hexdigest(),
        "safe_diagnostic_categories": errors,
        "table_progress": [list(item) for item in progress],
    }


def dump(local: LocalDatabase, archive: OwnedFile, record: Record) -> None:
    verify_database(local, "n28-source")
    archive.verify()
    with archive.path.open("wb") as stream:
        record.update(
            tool_command(
                local,
                [
                    "pg_dump",
                    "--format=custom",
                    "--username=postgres",
                    "--dbname=opspilot_n07_local",
                ],
                stdout=stream,
            )
        )
    require(record["exit_code"] == 0, "Logical backup failed")
    record.update(archive.facts())


def corrupt(archive: OwnedFile, destination: OwnedFile) -> Record:
    facts = archive.facts()
    require(facts["bytes"] > 1024, "Archive is too small for a late truncation")
    destination.verify()
    # Keep the header and directory; truncate the final compressed table stream.
    retained = facts["bytes"] - 128
    with archive.path.open("rb") as source, destination.path.open("wb") as target:
        while retained:
            block = source.read(min(retained, 1024 * 1024))
            require(bool(block), "Unexpected archive read boundary")
            target.write(block)
            retained -= len(block)
    return destination.facts()


def restore(
    local: LocalDatabase,
    archive: OwnedFile,
    expected_sha256: str,
    record: Record,
    *,
    expected_failure: bool,
) -> None:
    verify_database(local, "n28-failure" if expected_failure else "n28-restore")
    facts = archive.facts()
    require(facts["sha256"] == expected_sha256, "Raw backup fingerprint changed")
    record["empty_target_before"] = checked_empty(local)
    with archive.path.open("rb") as stream:
        record["command"] = tool_command(
            local,
            [
                "pg_restore",
                "--single-transaction",
                "--exit-on-error",
                "--verbose",
                "--no-owner",
                "--username=postgres",
                "--dbname=opspilot_n07_local",
            ],
            stdin=stream,
        )
    if expected_failure:
        require(
            record["command"]["exit_code"] != 0,
            "Truncated archive unexpectedly restored",
        )
        record["empty_target_after"] = checked_empty(local)
        record["status"] = "expected_failure_observed"
    else:
        require(record["command"]["exit_code"] == 0, "Isolated restore failed")
        record["status"] = "restored"


def recovery_metrics(
    watermark: datetime,
    incident: datetime,
    elapsed: float,
) -> Record:
    require(
        watermark.tzinfo is not None and incident.tzinfo is not None,
        "Recovery timestamps must include timezone",
    )
    rpo = (incident - watermark).total_seconds()
    require(
        math.isfinite(rpo) and math.isfinite(elapsed) and rpo >= 0 and elapsed >= 0,
        "Recovery clock ordering is invalid",
    )
    return {
        "watermark_recorded_at": watermark.isoformat(),
        "incident_at": incident.isoformat(),
        "recovery_point_age_seconds": rpo,
        "rpo_target_seconds": RPO_TARGET_SECONDS,
        "rpo_target_met": rpo <= RPO_TARGET_SECONDS,
        "recovery_time_seconds": elapsed,
        "rto_target_seconds": RTO_TARGET_SECONDS,
        "rto_target_met": elapsed <= RTO_TARGET_SECONDS,
        "scope": (
            "Observed logical snapshot freshness from the successfully "
            "acknowledged marker's "
            "precommit recorded_at timestamp "
            "to declared source loss; not a continuous WAL/PITR guarantee. "
            "RTO includes owned source removal, failed restore attempt/cleanup, "
            "fresh target provisioning, restore, business and task resumption checks."
        ),
    }


def interrupt(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def exercise(
    output: Path, report: Record, files: list[OwnedFile], inventory: Inventory
) -> None:
    archive = OwnedFile.create(output / "owned-backup.dump")
    files.append(archive)
    truncated = OwnedFile.create(output / "owned-truncated.dump")
    files.append(truncated)
    report["raw_backup_policy"] = {
        "purpose": "Synthetic local restore and task recovery proof only",
        "holder": "This local invocation under the current OS account",
        "access": "Private output directory0700 and raw files0600; no upload",
        "expiry": "Invocation finalization, including failure or interruption",
        "deletion_boundary": (
            "Only exact recorded regular-file inodes and owned labelled containers"
        ),
        "cloud_or_real_data_retention_approved": False,
    }
    with database(scope="n28-source", on_reserved=inventory.reserve) as source:
        print(
            "Owned source database ready; preparing persisted synthetic work.",
            flush=True,
        )
        verify_database(source, "n28-source")
        report["database_version"] = source.version
        report["tool_versions"] = {
            name: source.docker.run("exec", source.container, name, "--version")
            for name in ("pg_dump", "pg_restore")
        }
        engine = create_engine(source.url, hide_parameters=True)
        try:
            migrate(engine.url.render_as_string(hide_password=False))
            with engine.begin() as connection:
                report["import_counts"] = import_fixtures(
                    connection, ROOT / "data/processed/n05"
                )
            context = prepare_source(engine)
            report["source_preparation"] = context.source_preparation
            baseline = snapshot(engine)
            report["backup_snapshot"] = baseline
            report["dump"] = {"status": "in_progress"}
            dump(source, archive, report["dump"])
            require(snapshot(engine) == baseline, "Source changed while taking backup")
            report["dump"]["status"] = "passed"
            report["truncated_archive"] = corrupt(archive, truncated)
            report["post_backup_marker"] = record_post_backup_marker(engine, context)
            with engine.connect() as connection:
                incident = connection.execute(
                    text("SELECT clock_timestamp()")
                ).scalar_one()
            require(
                isinstance(incident, datetime),
                "Database clock did not return a timestamp",
            )
            report["incident_at"] = incident.isoformat()
            report["backup_marker"] = context.backup_marker
            recovery_started = time.monotonic()
        finally:
            engine.dispose()
    try:
        report["source_removed_before_restore"] = all(
            item["removed"] for item in inventory.removed()
        )
        require(
            report["source_removed_before_restore"],
            "Source was not removed before recovery",
        )
        print(
            "Source removed; recovery timing includes failed and successful "
            "restore attempts.",
            flush=True,
        )
        report["failed_restore"] = {
            "status": "in_progress",
            "injection": "Last128bytes removed from this invocation's archive",
        }
        with database(scope="n28-failure", on_reserved=inventory.reserve) as failed:
            restore(
                failed,
                truncated,
                report["truncated_archive"]["sha256"],
                report["failed_restore"],
                expected_failure=True,
            )
        print(
            "Corrupt backup rejected; failed target contains no partial "
            "restore objects.",
            flush=True,
        )
        report["successful_restore"] = {"status": "in_progress"}
        with database(scope="n28-restore", on_reserved=inventory.reserve) as target:
            restore(
                target,
                archive,
                report["dump"]["sha256"],
                report["successful_restore"],
                expected_failure=False,
            )
            engine = create_engine(target.url, hide_parameters=True)
            try:
                report["restored_data"] = {}
                verify_restored(
                    engine, context, baseline, observations=report["restored_data"]
                )
                report["task_resumption"] = {}
                resume_restored(engine, context, observations=report["task_resumption"])
                elapsed = time.monotonic() - recovery_started
                report["verified_at"] = datetime.now(UTC).isoformat()
                report["recovery"] = recovery_metrics(
                    datetime.fromisoformat(context.backup_marker["recorded_at"]),
                    incident,
                    elapsed,
                )
                require(
                    report["recovery"]["rpo_target_met"]
                    and report["recovery"]["rto_target_met"],
                    "Recovery target missed",
                )
            finally:
                engine.dispose()
    except (Exception, KeyboardInterrupt):
        report["recovery_incomplete"] = {
            "status": "failed",
            "elapsed_until_failure_seconds": time.monotonic() - recovery_started,
            "failure_observed_at": datetime.now(UTC).isoformat(),
        }
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        output = output_directory(args.output)
    except (OSError, ValueError):
        print(
            "Use a fresh qa/n28-restore-* directory; existing results are preserved.",
            file=sys.stderr,
        )
        return 3
    report: Record = {
        "node_id": "N28",
        "status": "not_completed",
        "started_at": datetime.now(UTC).isoformat(),
        "paid_model_calls": 0,
        "cloud_calls": 0,
        "remote_writes": False,
    }
    files: list[OwnedFile] = []
    inventory = Inventory()
    previous = signal.signal(signal.SIGTERM, interrupt)
    source: Record | None = None
    code = 1
    try:
        source = source_snapshot(ROOT)
        write_new(
            output / "protocol.json",
            {
                "node_id": "N28",
                "frozen_at": datetime.now(UTC).isoformat(),
                "source": source,
                "database_image": IMAGE,
                "source_and_target": "Fresh owned labelled local databases only",
                "backup": "pg_dump custom archive; quiescent synthetic source",
                "restore": "pg_restore single transaction into empty isolated targets",
                "rpo_target_seconds": RPO_TARGET_SECONDS,
                "rto_target_seconds": RTO_TARGET_SECONDS,
            },
        )
        exercise(output, report, files, inventory)
        report["status"] = "passed"
        code = 0
    except (Exception, KeyboardInterrupt) as error:
        report.update(status="failed", failure_type=type(error).__name__)
        print(
            f"Restore rehearsal stopped ({type(error).__name__}); "
            "observations retained.",
            file=sys.stderr,
        )
    finally:
        signal.signal(signal.SIGTERM, previous)
        cleanup: Record = {"raw_archives": [], "databases": []}
        for archive in files:
            entry: Record = {"file": archive.path.name, "removed": False}
            try:
                archive.remove()
                entry["removed"] = True
            except Exception as error:
                entry["failure_type"] = type(error).__name__
            cleanup["raw_archives"].append(entry)
        try:
            cleanup["databases"] = inventory.removed()
            cleanup["all_removed"] = all(
                item["removed"]
                for item in cleanup["raw_archives"] + cleanup["databases"]
            )
        except Exception as error:
            cleanup.update(all_removed=False, failure_type=type(error).__name__)
        report["cleanup"] = cleanup
        try:
            report["source_unchanged"] = (
                source is not None and source_snapshot(ROOT) == source
            )
        except Exception:
            report["source_unchanged"] = False
        if not cleanup["all_removed"] or not report["source_unchanged"]:
            report["status"] = "failed"
            code = 1
        report["finished_at"] = datetime.now(UTC).isoformat()
        write_new(output / "summary.json", report)
        print(
            "N28 local restore passed; owned databases and raw backups removed."
            if code == 0
            else "N28 restore failed; check saved observations and cleanup.",
            flush=True,
        )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
