"""Owned local proof of additive migration compatibility and exactly-once DDL.

This checks the existing order/authorization service surface on schemas eight and
nine. It is not proof that the entire current API works on schema eight, nor a
reviewed old-image compatibility or cloud rollback claim.
"""

import argparse
import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import FrameType
from typing import Any, cast

from scripts.release_gate import source_snapshot
from sqlalchemy import Engine, create_engine, func, inspect, select, text

from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService, AuthzError
from app.db import models as m
from app.db.fixtures import import_fixtures
from app.db.local import IMAGE, LocalDatabase, database
from app.db.migrate import LOCK_ID, ROOT, current, local_url, migrate

PREVIOUS_SCHEMA = "0008_confirmed_tickets"
CURRENT_SCHEMA = "0009_operational_metrics"
METRIC_FUNCTION = "public.opspilot_service_metrics(text,text,date,date,date,date)"
AS_OF = datetime(2026, 10, 14, 12, tzinfo=UTC)
SOURCE = ROOT / "data/processed/n05"
type Record = dict[str, Any]


def require(condition: bool, message: str) -> None:
    """Proof conditions remain active with Python optimization enabled."""
    if not condition:
        raise ValueError(message)


def schema_snapshot(engine: Engine) -> Record:
    """Read only fixed schema/business facts, retaining digests rather than rows."""
    local_url(engine.url.render_as_string(hide_password=False))
    with engine.connect() as connection:
        facts: Record = {}
        for name in m.BUSINESS_TABLES:
            rows = list(
                connection.execute(
                    text(
                        f"SELECT row_to_json(record)::text AS value FROM {name} record "
                        "ORDER BY value"
                    )
                ).scalars()
            )
            facts[name] = {
                "count": len(rows),
                "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest(),
            }
        return {
            "schema_revision": current(connection),
            "metric_function_oid": connection.scalar(
                text("SELECT to_regprocedure(:name)::oid"), {"name": METRIC_FUNCTION}
            ),
            "business_tables": facts,
            "effects": {
                name: int(
                    connection.scalar(select(func.count()).select_from(table)) or 0
                )
                for name, table in {
                    "tickets": m.tickets,
                    "confirmations": m.confirmations,
                    "action_results": m.results,
                }.items()
            },
        }


def seed_scope(engine: Engine) -> tuple[str, Record]:
    """Bind one fresh synthetic session to independently read fixture expectations."""
    rows = [
        json.loads(line) for line in (SOURCE / "orders.jsonl").read_text().splitlines()
    ]
    own = min(
        (r for r in rows if r["owner_actor_id"] == "syn-actor-a-01"),
        key=lambda r: r["order_id"],
    )
    peer = min(
        (
            r
            for r in rows
            if r["org_id"] == "syn-org-a" and r["owner_actor_id"] != "syn-actor-a-01"
        ),
        key=lambda r: r["order_id"],
    )
    other = min(
        (r for r in rows if r["org_id"] == "syn-org-b"), key=lambda r: r["order_id"]
    )
    token = secrets.token_urlsafe(32)
    with engine.begin() as connection:
        now = cast(datetime, connection.scalar(select(func.clock_timestamp())))
        connection.execute(
            m.sessions.insert().values(
                id="session-" + uuid.uuid4().hex,
                org_id="syn-org-a",
                user_id="syn-actor-a-01",
                token_hash=digest(token),
                csrf_hash=digest(secrets.token_hex(32)),
                created_at=now,
                expires_at=now + timedelta(minutes=10),
            )
        )
    return token, {
        "own_order": own["order_id"],
        "peer_order": peer["order_id"],
        "other_org_order": other["order_id"],
        "expected_amount": own["amount"],
        "expected_currency": own["currency"],
        "expected_status": own["status"],
        "expected_policy_versions": sorted(
            [p["document_id"], p["version"]]
            for p in (
                json.loads(line)
                for line in (SOURCE / "policies.jsonl").read_text().splitlines()
            )
            if p["org_id"] == "syn-org-a"
            and p["region"] == "SG"
            and p["status"] == "published"
            and "service" in p["acl_roles"]
            and datetime.fromisoformat(p["valid_from"]) <= AS_OF
            and (p["valid_to"] is None or datetime.fromisoformat(p["valid_to"]) > AS_OF)
        ),
    }


def old_surface(engine: Engine, token: str, plan: Record) -> Record:
    """Run pre-existing scoped reads; no current-container schema-eight claim."""
    service = AuthorizationService(SessionStore(engine))
    own = service.order(token, plan["own_order"])
    actual = {
        "amount": str(own["amount"]),
        "currency": own["currency"],
        "status": own["status"],
    }
    require(
        actual == {key: plan["expected_" + key] for key in actual},
        "Authorized order differs from fixture",
    )
    denied: Record = {}
    for label, credential, order_id, expected in (
        ("same_org_other_owner", token, plan["peer_order"], (404, "NOT_FOUND")),
        ("other_org", token, plan["other_org_order"], (404, "NOT_FOUND")),
        ("unauthenticated", "", plan["own_order"], (401, "UNAUTHENTICATED")),
    ):
        try:
            service.order(credential, order_id)
        except AuthzError as error:
            require(
                (error.status_code, error.code) == expected, "Unexpected scoped denial"
            )
            denied[label] = {"status_code": error.status_code, "code": error.code}
        else:
            raise ValueError("An unauthorized order was returned")
    policies = service.policies(token, "SG", AS_OF)
    require(bool(policies), "The authorized policy surface is empty")
    require(
        [[p["document_id"], p["version"]] for p in policies]
        == plan["expected_policy_versions"],
        "Policy scope/version differs from frozen fixture",
    )
    return {
        "order": actual,
        "denials": denied,
        "policy_versions": [[p["document_id"], p["version"]] for p in policies],
        "transport": "direct_existing_service_calls_not_full_API_or_old_image",
    }


def install_counter(engine: Engine) -> None:
    """Instrument only the fresh disposable database, outside application schema."""
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE n27_migration_observations (function_oid oid NOT NULL)")
        )
        connection.execute(
            text("""
CREATE FUNCTION public.n27_observe_function() RETURNS event_trigger
LANGUAGE plpgsql AS $$
BEGIN
 INSERT INTO public.n27_migration_observations(function_oid)
 SELECT objid FROM pg_event_trigger_ddl_commands()
 WHERE command_tag='CREATE FUNCTION'
   AND objid=to_regprocedure(
     'public.opspilot_service_metrics(text,text,date,date,date,date)')::oid;
END $$;
""")
        )
        connection.execute(
            text("""
CREATE EVENT TRIGGER n27_observe_metric_create ON ddl_command_end
WHEN TAG IN ('CREATE FUNCTION') EXECUTE FUNCTION public.n27_observe_function();
""")
        )


def concurrent_upgrade(engine: Engine, report: Record) -> None:
    """Observe both real migration processes waiting on the actual advisory lock."""
    url = engine.url.render_as_string(hide_password=False)
    local_url(url)
    prefix = "n27-migration-" + uuid.uuid4().hex
    processes: list[subprocess.Popen[str]] = []
    report.update(processes=[], waiting_processes_observed=0)
    try:
        with engine.begin() as blocker:
            blocker.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_ID}
            )
            for index in range(2):
                process = subprocess.Popen(
                    [sys.executable, "-m", "app.db.migrate", "upgrade", CURRENT_SCHEMA],
                    cwd=ROOT,
                    env={
                        "PATH": os.environ.get("PATH", ""),
                        "PYTHONPATH": f"{ROOT / 'backend'}:{ROOT}",
                        "OPSPILOT_DATABASE_URL": url,
                        "PGAPPNAME": prefix + str(index),
                    },
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                processes.append(process)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with engine.connect() as connection:
                    waiting = int(
                        connection.scalar(
                            text("""
SELECT count(*) FROM pg_stat_activity
WHERE application_name LIKE :prefix AND wait_event_type='Lock' AND wait_event='advisory'
"""),
                            {"prefix": prefix + "%"},
                        )
                        or 0
                    )
                report["waiting_processes_observed"] = waiting
                if waiting == 2:
                    break
                time.sleep(0.025)
            require(
                report["waiting_processes_observed"] == 2,
                "Both migration lock waiters were not observed",
            )
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            report["processes"].append(
                {
                    "exit_code": process.returncode,
                    "stdout_sha256": hashlib.sha256(stdout.encode()).hexdigest(),
                    "stderr_sha256": hashlib.sha256(stderr.encode()).hexdigest(),
                }
            )
            require(process.returncode == 0, "A migration process failed")
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        report["all_processes_reaped"] = all(p.poll() is not None for p in processes)


def exercise(engine: Engine, report: Record) -> None:
    """Require an empty local database supplied by the owning test/lab lifecycle."""
    local_url(engine.url.render_as_string(hide_password=False))
    require(
        not inspect(engine).get_table_names(),
        "Compatibility proof requires a fresh empty database",
    )
    url = engine.url.render_as_string(hide_password=False)
    migrate(url, PREVIOUS_SCHEMA)
    with engine.begin() as connection:
        report["import_counts"] = import_fixtures(connection, SOURCE)
    token, plan = seed_scope(engine)
    report["plan"] = plan
    report["before"] = schema_snapshot(engine)
    report["old_surface_before"] = old_surface(engine, token, plan)
    require(
        report["before"]["metric_function_oid"] is None,
        "Prior schema unexpectedly has the new function",
    )
    install_counter(engine)
    report["concurrent_migrations"] = {}
    concurrent_upgrade(engine, report["concurrent_migrations"])
    report["after_upgrade"] = schema_snapshot(engine)
    report["old_surface_after"] = old_surface(engine, token, plan)
    migrate(url, CURRENT_SCHEMA)
    report["after_repeat"] = schema_snapshot(engine)
    report["old_surface_recreated"] = old_surface(engine, token, plan)
    with engine.connect() as connection:
        report["observed_create_function_statements"] = int(
            connection.scalar(text("SELECT count(*) FROM n27_migration_observations"))
            or 0
        )
        report["observed_function_oids"] = list(
            connection.execute(
                text("SELECT function_oid FROM n27_migration_observations")
            ).scalars()
        )
    with engine.begin() as connection:
        connection.execute(text("DROP EVENT TRIGGER n27_observe_metric_create"))
        connection.execute(text("DROP FUNCTION public.n27_observe_function()"))
        connection.execute(text("DROP TABLE n27_migration_observations"))
    report["after_service_recreation"] = schema_snapshot(engine)
    require(
        report["before"]["schema_revision"] == PREVIOUS_SCHEMA,
        "Unexpected prior schema",
    )
    require(
        report["after_upgrade"]["schema_revision"] == CURRENT_SCHEMA,
        "Unexpected upgraded schema",
    )
    require(
        report["observed_create_function_statements"] == 1,
        "Additive function DDL did not run exactly once",
    )
    require(
        report["observed_function_oids"]
        == [report["after_upgrade"]["metric_function_oid"]],
        "DDL identity differs from restored function",
    )
    require(
        report["before"]["business_tables"]
        == report["after_upgrade"]["business_tables"],
        "Migration changed business rows",
    )
    require(
        report["after_upgrade"]
        == report["after_repeat"]
        == report["after_service_recreation"],
        "Repeat migration or service recreation changed schema/data",
    )
    require(
        report["old_surface_before"]
        == report["old_surface_after"]
        == report["old_surface_recreated"],
        "Old order/authorization surface changed",
    )
    require(
        not any(report["after_upgrade"]["effects"].values()),
        "Unexpected business effect",
    )
    report.update(
        status="passed",
        application_rollback_downgrades_database=False,
        current_full_api_on_previous_schema_tested=False,
        reviewed_previous_image_compatibility_proven=False,
        destructive_migration_executed=False,
    )


def output_directory(value: Path) -> Path:
    path = value.absolute()
    if (
        path.parent != ROOT / "qa"
        or not path.name.startswith("n27-migration-")
        or any(p.is_symlink() for p in (path, *path.parents))
    ):
        raise ValueError("Use a fresh immediate qa/n27-migration-* directory")
    path.mkdir(mode=0o700)
    return path


def write_new(path: Path, value: Any) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def interrupt(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        output = output_directory(args.output)
    except (OSError, ValueError):
        print(
            "Use a fresh qa/n27-migration-* directory; existing results are preserved.",
            file=sys.stderr,
        )
        return 3
    source = source_snapshot(ROOT)
    write_new(
        output / "protocol.json",
        {
            "node_id": "N27",
            "frozen_at": datetime.now(UTC).isoformat(),
            "source": source,
            "previous_schema": PREVIOUS_SCHEMA,
            "current_schema": CURRENT_SCHEMA,
            "method": (
                "Existing service surface, two blocked migration processes, "
                "once-only DDL counter, repeat no-op; no downgrade"
            ),
            "database_image": IMAGE,
            "model_calls": 0,
            "cloud_calls": 0,
        },
    )
    report: Record = {
        "node_id": "N27",
        "started_at": datetime.now(UTC).isoformat(),
        "status": "not_completed",
        "proof": {},
        "owned_database_removed": None,
    }
    local: LocalDatabase | None = None
    code = 1
    previous = signal.signal(signal.SIGTERM, interrupt)
    try:
        with database() as local:
            print(
                "Owned migration database ready; verifying additive compatibility.",
                flush=True,
            )
            report["database_version"] = local.version
            engine = create_engine(local.url, hide_parameters=True)
            try:
                exercise(engine, report["proof"])
            finally:
                engine.dispose()
        report["status"] = "passed"
        code = 0
    except (Exception, KeyboardInterrupt) as error:
        report.update(status="failed", failure_type=type(error).__name__)
        print(
            f"Migration rehearsal stopped ({type(error).__name__}); "
            "observations retained.",
            file=sys.stderr,
        )
    finally:
        signal.signal(signal.SIGTERM, previous)
        if local is not None:
            try:
                report["owned_database_removed"] = not bool(
                    local.docker.run(
                        "container",
                        "ls",
                        "--all",
                        "--filter",
                        f"id={local.container}",
                        "--quiet",
                    )
                )
            except Exception as error:
                report["cleanup_failure_type"] = type(error).__name__
        report["source_unchanged"] = source_snapshot(ROOT) == source
        if not report["owned_database_removed"] or not report["source_unchanged"]:
            report["status"] = "failed"
            code = 1
        report["finished_at"] = datetime.now(UTC).isoformat()
        write_new(output / "summary.json", report)
        print(
            "Owned migration database removed."
            if report["owned_database_removed"]
            else "Database cleanup remains unconfirmed.",
            flush=True,
        )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
