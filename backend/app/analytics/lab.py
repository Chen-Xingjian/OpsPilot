"""Owned local analytics proof with real restricted SQL and fixed metric oracles."""

import argparse
import hashlib
import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from app.analytics.local import local_reader
from app.auth.config import AuthConfig
from app.auth.store import SessionStore
from app.config import Settings
from app.db.fixtures import import_fixtures
from app.db.local import IMAGE, LocalDatabase, database
from app.db.migrate import ROOT, current, migrate
from app.main import create_app
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions

ORIGIN = "https://127.0.0.1:9743"
PARAMS = {
    "metric": "delayed_order_rate",
    "region": "SG",
    "group_by": "day",
    "baseline_start": "2026-09-01",
    "baseline_end": "2026-09-08",
    "current_start": "2026-09-08",
    "current_end": "2026-09-15",
}


def exercise(
    engine: Engine,
    emit: Callable[[str], None] = print,
    observations: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Use only a freshly owned migrated database with the frozen N05 fixtures."""
    with engine.begin() as connection:
        ingest(connection, SOURCE)
        tokens = _seed_lab_sessions(connection)
    if observations is None:
        observations = {}
    for name in (
        "restricted_database",
        "analyst_comparison",
        "capability_boundaries",
        "reader_cleanup",
    ):
        observations[name] = {"status": "not_run"}
    with local_reader(engine) as reader:
        role = reader.url.username
        observations["restricted_database"] = {"status": "in_progress"}
        with reader.connect() as connection:
            principal = connection.scalar(text("SELECT current_user"))
            readonly = connection.scalar(text("SHOW transaction_read_only"))
            privileged = connection.scalar(
                text(
                    "SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls "
                    "FROM pg_roles WHERE rolname=current_user"
                )
            )
        assert principal == role and readonly == "on" and privileged is False
        denials = []
        for statement in (
            "SELECT id FROM public.orders LIMIT 1",
            "UPDATE public.orders SET amount=amount WHERE false",
            "CREATE TEMP TABLE unauthorized_probe (id integer)",
        ):
            try:
                with reader.begin() as connection:
                    # Removing a convenience default must not grant table/DDL rights.
                    connection.execute(text("SET LOCAL transaction_read_only = off"))
                    connection.execute(text(statement))
            except DBAPIError as error:
                code = getattr(error.orig, "sqlstate", None)
                assert code == "42501", code
                denials.append(code)
            else:
                raise AssertionError("Restricted database privilege was bypassed")
        observations["restricted_database"] = {
            "status": "passed",
            "actual_restricted_login": True,
            "transaction_read_only": readonly,
            "raw_select_write_temp_denials": denials,
        }
        emit(
            "1/4 Restricted login: raw rows, writes "
            "and temporary-table creation denied."
        )
        config = AuthConfig(
            origin=ORIGIN,
            domain="https://synthetic.auth.ap-southeast-1.amazoncognito.com",
            client_id="syntheticclient",
            issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Synthetic",
            database_url=engine.url.render_as_string(hide_password=False),
        )
        app = create_app(
            Settings("development"),
            auth_config=config,
            auth_store=SessionStore(engine),
            analytics_engine=reader,
        )
        with TestClient(app, base_url=ORIGIN) as client:
            client.cookies.set(
                "__Host-opspilot-session", tokens[("syn-org-a", "analyst")]
            )
            observations["analyst_comparison"] = {"status": "in_progress"}
            response = client.get("/api/analytics/service-metrics", params=PARAMS)
            assert response.status_code == 200, response.status_code
            result = response.json()
            # These literals are independently enumerated from frozen order rows,
            # not computed by or copied from the SQL query during this rehearsal.
            assert (
                result["baseline"]["delayed_orders"],
                result["baseline"]["eligible_orders"],
            ) == (111, 114)
            assert (
                result["current"]["delayed_orders"],
                result["current"]["eligible_orders"],
            ) == (194, 206)
            assert result["change_percentage_points"] == "-3.193664"
            assert result["scope"] == "organization_aggregate"
            assert {item["document_id"] for item in result["guidance"]["evidence"]} <= {
                "syn-policy-a-05",
                "syn-policy-a-06",
            }
            assert result["model_status"] == "not_used"
            observations["analyst_comparison"] = {
                "status": "passed",
                "baseline": {
                    k: result["baseline"][k]
                    for k in ("eligible_orders", "delayed_orders", "delay_rate")
                },
                "current": {
                    k: result["current"][k]
                    for k in ("eligible_orders", "delayed_orders", "delay_rate")
                },
                "percentage_point_change": result["change_percentage_points"],
                "guidance_status": result["guidance"]["status"],
                "snapshot_sha256": result["data"]["snapshot_sha256"],
            }
            emit(
                "2/4 Analyst aggregate: 111/114 versus 194/206; "
                "-3.193664 percentage points."
            )
            observations["capability_boundaries"] = {"status": "in_progress"}
            assert client.get("/api/orders/syn-order-000553").status_code == 403
            assert (
                client.get(
                    "/api/analytics/service-metrics",
                    params={**PARAMS, "org_id": "syn-org-b"},
                ).status_code
                == 422
            )
            assert (
                client.get(
                    "/api/analytics/service-metrics",
                    params={**PARAMS, "metric": "SELECT * FROM orders"},
                ).status_code
                == 422
            )
            client.cookies.set(
                "__Host-opspilot-session", tokens[("syn-org-a", "service")]
            )
            own = client.get("/api/analytics/service-metrics", params=PARAMS).json()
            assert own["scope"] == "own_orders"
            assert (
                own["baseline"]["eligible_orders"],
                own["current"]["eligible_orders"],
            ) == (6, 9)
            client.cookies.clear()
            assert (
                client.get("/api/analytics/service-metrics", params=PARAMS).status_code
                == 401
            )
            observations["capability_boundaries"] = {
                "status": "passed",
                "analyst_raw_order": 403,
                "forged_organization": 422,
                "arbitrary_sql_metric": 422,
                "service_denominators": [6, 9],
                "signed_out": 401,
            }
            emit(
                "3/4 Analyst raw detail stays denied; "
                "service counts only its own 6/9 orders."
            )
    observations["reader_cleanup"] = {"status": "in_progress"}
    with engine.connect() as connection:
        removed = (
            connection.scalar(
                text("SELECT count(*) FROM pg_roles WHERE rolname=:role"),
                {"role": role},
            )
            == 0
        )
    assert removed
    observations["reader_cleanup"] = {
        "status": "passed",
        "owned_reader_role_removed": True,
    }
    emit("4/4 Owned restricted database login removed.")
    return {
        "status": "passed",
        "scenarios": observations,
        "real_model_calls": 0,
        "real_customer_effects": False,
        "scope": (
            "Actual isolated PostgreSQL and a separate restricted LOGIN; "
            "actual in-process HTTP endpoints with synthetic sessions, "
            "not live identity or owner acceptance."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = args.output.open("x", encoding="utf-8")
    except FileExistsError:
        parser.error("Preserve the existing result and choose a new output path")
    report: dict[str, Any] = {
        "node_id": "N17",
        "started_at": datetime.now(UTC).isoformat(),
        "status": "not_completed",
        "database_image": IMAGE,
        "owned_database_removed": None,
        "scenarios": {},
    }
    code = 1
    owned: LocalDatabase | None = None
    try:
        source_paths = sorted((ROOT / "backend/app/analytics").rglob("*.py")) + [
            ROOT / "backend/migrations/versions/0009_operational_metrics.py"
        ]
        report["source_sha256"] = {
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in source_paths
        }
        print(
            "Preparing an owned local database for the "
            "N17 restricted-analytics rehearsal.",
            flush=True,
        )
        with database() as local:
            owned = local
            migrate(local.url)
            engine = create_engine(local.url)
            try:
                with engine.begin() as connection:
                    report["import_counts"] = import_fixtures(connection, SOURCE)
                    report["schema_revision"] = current(connection)
                report.update(
                    exercise(
                        engine,
                        lambda message: print(message, flush=True),
                        report["scenarios"],
                    )
                )
            finally:
                engine.dispose()
        code = 0
        print("N17 scenario checks passed; confirming cleanup.", flush=True)
    except (Exception, KeyboardInterrupt) as error:
        report.update(status="failed", failure_type=type(error).__name__)
        for item in report["scenarios"].values():
            if item["status"] == "in_progress":
                item.update(status="failed", failure_type=type(error).__name__)
        print(
            f"Rehearsal stopped ({type(error).__name__}); inspect the retained result.",
            file=sys.stderr,
        )
    finally:
        if owned is not None:
            try:
                remaining = owned.docker.run(
                    "container",
                    "ls",
                    "--all",
                    "--filter",
                    "id=" + owned.container,
                    "--no-trunc",
                    "--format",
                    "{{.ID}}",
                )
                report["owned_database_removed"] = not bool(remaining)
            except Exception as cleanup_error:
                report["cleanup_error_type"] = type(cleanup_error).__name__
        if report["owned_database_removed"] is True:
            print("Owned disposable database removed.", flush=True)
        elif owned is not None:
            code = 1
            report["status"] = "failed"
            print("Owned database cleanup could not be confirmed.", file=sys.stderr)
        report["finished_at"] = datetime.now(UTC).isoformat()
        with handle:
            json.dump(report, handle, indent=2, ensure_ascii=True, default=str)
            handle.write("\n")
    raise SystemExit(code)


if __name__ == "__main__":
    main()
