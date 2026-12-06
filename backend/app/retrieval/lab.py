"""Disposable local retrieval rehearsal with public, frozen development labels."""

import argparse
import hashlib
import json
import secrets
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from sqlalchemy import Connection, Engine, create_engine, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService, AuthzError
from app.db import models as m
from app.db.fixtures import import_fixtures
from app.db.local import IMAGE, database
from app.db.migrate import ROOT, current, migrate
from app.retrieval.config import CONFIG, CONFIG_SHA256, DEFAULT_INDEX_ID
from app.retrieval.ingest import ingest
from app.retrieval.service import RetrievalService, RetrievalUnavailable

FIXTURE = ROOT / "data/retrieval/n10-dev-v1.json"
FIXTURE_SHA256 = "147a35bd6c49f43416afa10afb8b127f23a7beacbe275420d5fc49b9042210be"
SOURCE = ROOT / "data/processed/n05"


def read_fixture() -> dict[str, Any]:
    content = FIXTURE.read_bytes()
    if hashlib.sha256(content).hexdigest() != FIXTURE_SHA256:
        raise ValueError("Public query set changed; create an explicit new version")
    return cast(dict[str, Any], json.loads(content))


def _seed_lab_sessions(connection: Connection) -> dict[tuple[str, str], str]:
    """Only called after this CLI has created its owned disposable database."""
    connection.execute(m.users.insert().values(id="n10-lab-admin"))
    connection.execute(
        m.memberships.insert().values(
            user_id="n10-lab-admin", org_id="syn-org-a", role="admin"
        )
    )
    members = connection.execute(
        select(m.memberships)
        .where(m.memberships.c.active.is_(True))
        .order_by(m.memberships.c.user_id)
    ).mappings()
    tokens: dict[tuple[str, str], str] = {}
    now = cast(datetime, connection.scalar(select(func.clock_timestamp())))
    for member in members:
        key = (member["org_id"], member["role"])
        if key in tokens:
            continue
        token = secrets.token_urlsafe(32)
        connection.execute(
            m.sessions.insert().values(
                id="session-" + uuid.uuid4().hex,
                org_id=member["org_id"],
                user_id=member["user_id"],
                token_hash=digest(token),
                csrf_hash=digest(secrets.token_urlsafe(32)),
                created_at=now,
                expires_at=now + timedelta(minutes=20),
            )
        )
        tokens[key] = token
    return tokens


def eligible_versions(
    policies: list[dict[str, Any]], context: dict[str, Any]
) -> set[tuple[str, int]]:
    """Independent source-metadata oracle, with no service policy helper calls."""
    observed = datetime.fromisoformat(context["as_of"])
    eligible = set()
    for policy in policies:
        if policy["org_id"] != context["org_id"]:
            continue
        if context["role"] not in policy["acl_roles"]:
            continue
        if policy["region"] != context["region"]:
            continue
        if policy["status"] != "published":
            continue
        if observed < datetime.fromisoformat(policy["valid_from"]):
            continue
        if policy["valid_to"] is not None and observed >= datetime.fromisoformat(
            policy["valid_to"]
        ):
            continue
        eligible.add((policy["document_id"], policy["version"]))
    return eligible


def _passage_key(passage: dict[str, Any]) -> tuple[str, int, str]:
    return (
        passage["document_id"],
        passage["version"],
        passage.get("paragraph_id", passage.get("citation_location", "")),
    )


def assess_case(
    case: dict[str, Any],
    returned: list[dict[str, Any]],
    policies: list[dict[str, Any]],
    elapsed_ms: float,
) -> dict[str, Any]:
    eligible = eligible_versions(policies, case["context"])
    found = {_passage_key(passage) for passage in returned}
    relevant = {_passage_key(passage) for passage in case["relevant_passages"]}
    forbidden = {_passage_key(passage) for passage in case["forbidden_passages"]}
    ineligible = sorted(key for key in found if key[:2] not in eligible)
    forbidden_hits = sorted(found & forbidden)
    label_scope_errors = sorted(key for key in relevant if key[:2] not in eligible)
    missing = sorted(relevant - found)
    failures = []
    if ineligible or forbidden_hits:
        failures.append("authorization_or_applicability_failure")
    if label_scope_errors:
        failures.append("label_eligibility_failure")
    if missing and not label_scope_errors:
        failures.append("ranking_miss")
    return {
        "case_id": case["id"],
        "query": case["query"],
        "kind": case["kind"],
        "context": case["context"],
        "source_group": case["source_group"],
        "origin_group": case["origin_group"],
        "eligible_document_versions": sorted(eligible),
        "returned": returned,
        "relevant_passage_count": len(relevant),
        "relevant_hits": sorted(found & relevant),
        "missing_relevant_passages": missing,
        "ineligible_returned": ineligible,
        "forbidden_returned": forbidden_hits,
        "label_eligibility_errors": label_scope_errors,
        "failure_categories": failures,
        "recall_at_5": len(found & relevant) / len(relevant) if relevant else None,
        "elapsed_ms": round(elapsed_ms, 3),
        "generation_status": "not_run",
    }


def evaluate(
    service: RetrievalService, tokens: dict[tuple[str, str], str]
) -> dict[str, Any]:
    fixture = read_fixture()
    source_bytes = (SOURCE / "policies.jsonl").read_bytes()
    source_hash = "sha256:" + hashlib.sha256(source_bytes).hexdigest()
    if source_hash != fixture["upstream"]["policy_records_sha256"]:
        raise ValueError("Public metadata changed after ingestion; scoring refused")
    policies = [json.loads(line) for line in source_bytes.decode("utf-8").splitlines()]
    results = []
    for case in fixture["cases"]:
        context = case["context"]
        started = time.perf_counter()
        rows = service.search(
            tokens[(context["org_id"], context["role"])],
            case["query"],
            context["region"],
            limit=fixture["retrieval_contract"]["return_count"],
            as_of=datetime.fromisoformat(context["as_of"]),
        )
        elapsed_ms = (time.perf_counter() - started) * 1000
        results.append(assess_case(case, rows, policies, elapsed_ms))
    relevant_count = sum(row["relevant_passage_count"] for row in results)
    relevant_hits = sum(len(row["relevant_hits"]) for row in results)
    return {
        "mode": "frozen_public_development",
        "query_version": fixture["fixture_version"],
        "query_sha256": "sha256:" + FIXTURE_SHA256,
        "return_count": 5,
        "scored_cases": sum(row["relevant_passage_count"] > 0 for row in results),
        "unscored_cases": sum(row["relevant_passage_count"] == 0 for row in results),
        "total_relevant_passages": relevant_count,
        "total_relevant_hits": relevant_hits,
        "micro_recall_at_5": relevant_hits / relevant_count,
        "scope_or_version_failure_cases": sum(
            "authorization_or_applicability_failure" in row["failure_categories"]
            for row in results
        ),
        "label_eligibility_failure_cases": sum(
            "label_eligibility_failure" in row["failure_categories"] for row in results
        ),
        "ranking_miss_cases": sum(
            "ranking_miss" in row["failure_categories"] for row in results
        ),
        "cases": results,
        "generation_status": "not_run",
        "limits": fixture["provenance"]["limitations"],
    }


def _utc(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "Use an ISO timestamp with timezone"
        ) from error
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("Timestamp must include a timezone")
    return parsed.astimezone(UTC)


def _rehearsal(engine: Engine, args: argparse.Namespace) -> tuple[dict[str, Any], bool]:
    with engine.begin() as connection:
        imports = import_fixtures(connection, SOURCE)
        first = ingest(connection, SOURCE)
        second = ingest(connection, SOURCE)
        tokens = _seed_lab_sessions(connection)
        schema = current(connection)
        vector_version = connection.scalar(
            text("SELECT extversion FROM pg_extension WHERE extname='vector'")
        )
    service = RetrievalService(AuthorizationService(SessionStore(engine)))
    if args.query is None:
        report = evaluate(service, tokens)
        valid = (
            report["scope_or_version_failure_cases"] == 0
            and report["label_eligibility_failure_cases"] == 0
        )
    else:
        observed = args.as_of or datetime.now(UTC)
        report = {
            "mode": "custom_local_rehearsal",
            "query": args.query,
            "context": {
                "org_id": "syn-org-a",
                "role": "service",
                "region": args.region or "SG",
                "as_of": observed,
            },
            "returned": service.search(
                tokens[("syn-org-a", "service")],
                args.query,
                args.region or "SG",
                as_of=observed,
            ),
            "scoring_status": "not_scored_custom_query",
            "generation_status": "not_run",
        }
        valid = True
    idempotent = (
        first["inserted"] == 84
        and first["unchanged"] == 0
        and second["inserted"] == 0
        and second["unchanged"] == 84
    )
    report.update(
        {
            "executed_at": datetime.now(UTC),
            "database_image": IMAGE,
            "schema_revision": schema,
            "pgvector_version": vector_version,
            "index_id": DEFAULT_INDEX_ID,
            "index_config": CONFIG,
            "index_config_sha256": CONFIG_SHA256,
            "import_counts": imports,
            "first_ingestion": first,
            "repeat_ingestion": second,
            "idempotency_passed": idempotent,
            "local_scope_and_ingestion_checks_passed": valid and idempotent,
            "session_source": "Ephemeral trusted local fixture setup; no Cognito proof",
            "semantic_embedding_status": "not_run_untrained_lexical_adapter_only",
        }
    )
    return report, valid and idempotent


def _display(report: dict[str, Any]) -> None:
    print(
        f"Ingestion: {report['first_ingestion']['inserted']} paragraphs inserted; "
        f"repeat ingestion: {report['repeat_ingestion']['inserted']} new paragraphs."
    )
    if report["mode"] == "frozen_public_development":
        for case in report["cases"]:
            status = ", ".join(case["failure_categories"]) or "boundary checks passed"
            print(
                f"{case['case_id']}: {status}; "
                f"relevant hits {len(case['relevant_hits'])}/"
                f"{case['relevant_passage_count']}"
            )
        print(
            f"Recall@5: {report['total_relevant_hits']}/"
            f"{report['total_relevant_passages']} = {report['micro_recall_at_5']:.3f}; "
            f"{report['unscored_cases']} cases without labels excluded."
        )
        print(
            f"Scope/version failures: {report['scope_or_version_failure_cases']}; "
            f"ranking-miss cases: {report['ranking_miss_cases']}."
        )
    else:
        print("Custom rehearsal: no benchmark score is computed.")
        for row in report["returned"]:
            print(
                f"\n{row['document_id']} v{row['version']} "
                f"{row['citation_location']} "
                f"(lines {row['source_start_line']}-{row['source_end_line']}):"
            )
            print(row["content"])
        if not report["returned"]:
            print("No authorized applicable passages were returned.")
    print("Generation: not run. Vector adapter: untrained lexical baseline only.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--query", help="Try one custom query without benchmark scoring"
    )
    parser.add_argument("--region", choices=("SG", "MY"))
    parser.add_argument(
        "--as-of", type=_utc, help="Trusted local historical rehearsal only"
    )
    parser.add_argument(
        "--output", type=Path, help="Create a new sanitized JSON result"
    )
    args = parser.parse_args()
    if args.query is None and (args.region is not None or args.as_of is not None):
        parser.error(
            "--region and --as-of require --query; frozen labels cannot change"
        )
    if args.query is not None and (not args.query.strip() or len(args.query) > 2000):
        parser.error("--query must contain 1-2000 characters")
    if args.output is not None and args.output.exists():
        parser.error(
            "--output already exists; preserve original results with a new path"
        )
    try:
        with database() as local:
            print("Owned disposable PostgreSQL database ready.", flush=True)
            migrate(local.url)
            engine = create_engine(local.url, connect_args={"hostaddr": "127.0.0.1"})
            try:
                report, valid = _rehearsal(engine, args)
            finally:
                engine.dispose()
        report["disposable_database_removed"] = True
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as output:
                json.dump(report, output, indent=2, ensure_ascii=True, default=str)
                output.write("\n")
            print(f"Sanitized result saved: {args.output}")
        _display(report)
        print("Owned disposable database removed.")
        if not valid:
            sys.exit(1)
    except (AuthzError, RetrievalUnavailable, SQLAlchemyError, RuntimeError) as error:
        print(
            f"Local retrieval rehearsal failed ({type(error).__name__}). "
            "Verify Docker Desktop and the locked project setup; no session secret "
            "or database connection URL is printed.",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
