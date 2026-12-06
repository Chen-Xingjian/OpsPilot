"""Frozen public development comparison in an owned disposable database.

Ranking misses remain visible and do not masquerade as scope or runtime passes.
No model-generated answer, shared database, or sealed evaluation is used here.
"""

import argparse
import hashlib
import json
import sys
import time
import uuid
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from typing import Any, Protocol, cast

from sqlalchemy import create_engine, text

from app.auth.store import SessionStore
from app.authz.service import AuthorizationService
from app.db.fixtures import import_fixtures
from app.db.local import IMAGE, database
from app.db.migrate import ROOT, current, migrate
from app.retrieval.ingest import ingest
from app.retrieval.lab import (
    SOURCE,
    _seed_lab_sessions,
    assess_case,
    read_fixture,
)

FIXTURE = ROOT / "evals/retrieval/n13-dev-v1.json"
FIXTURE_SHA256 = "a23ec6ec124097939de1d5c44e83be2de5189c13b63792bcb4eb1107be9b3a6a"
ARMS = ("lexical", "bm25", "semantic", "rrf")
FROZEN_MODEL_CONFIG_SHA256 = (
    "6ef1b62d08350c2f603293fa55c917682939ff65e36f563cb5b786248ee536b2"
)

MODEL_FREEZE_CHANGE = {
    "date": "2026-10-28",
    "previous_config_sha256": (
        "40cabad517f3365e6f746cefecd679933aa6462cb06562353f1b9414bb0d08da"
    ),
    "current_config_sha256": FROZEN_MODEL_CONFIG_SHA256,
    "reason": (
        "Prospective manifest clarification: encoder version, special tokens and "
        "padding are explicit before the first retrieval evaluation."
    ),
    "evaluation_executed_before_change": False,
    "query_or_label_changes": False,
}


class ComparisonService(Protocol):
    def compare(
        self,
        token: str,
        query: str,
        region: str,
        *,
        limit: int = 5,
        as_of: datetime | None = None,
    ) -> dict[str, Any]: ...


def read_comparison_fixture() -> dict[str, Any]:
    content = FIXTURE.read_bytes()
    if hashlib.sha256(content).hexdigest() != FIXTURE_SHA256:
        raise ValueError("Public N13 queries changed; preserve and version the set")
    fixture = cast(dict[str, Any], json.loads(content))
    if FIXTURE.with_suffix(".sha256").read_text().strip() != (
        FIXTURE_SHA256 + "  " + FIXTURE.name
    ):
        raise ValueError("N13 query sidecar digest changed")
    original = read_fixture()
    if fixture["cases"][:12] != original["cases"] or len(fixture["cases"]) != 16:
        raise ValueError("Original development cases or declared count changed")
    if fixture["split"] != "development":
        raise ValueError("Only the frozen public development split is permitted")
    return fixture


def read_policies(fixture: dict[str, Any]) -> list[dict[str, Any]]:
    content = (SOURCE / "policies.jsonl").read_bytes()
    if (
        "sha256:" + hashlib.sha256(content).hexdigest()
        != fixture["upstream"]["policy_records_sha256"]
    ):
        raise ValueError("Public metadata changed; independent scoring refused")
    return [json.loads(row) for row in content.splitlines()]


def summarize_arm(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Runtime failures remain in labelled denominators; zero labels never do."""
    relevant = sum(row["relevant_passage_count"] for row in results)
    hits = sum(len(row["relevant_hits"]) for row in results)
    not_run = sum(row.get("attempts", 1) == 0 for row in results)
    attempted_relevant = sum(
        row["relevant_passage_count"] for row in results if row.get("attempts", 1) > 0
    )
    return {
        "case_count": len(results),
        "declared_labelled_cases": sum(
            row["relevant_passage_count"] > 0 for row in results
        ),
        "scored_cases": sum(
            row["relevant_passage_count"] > 0 and row.get("attempts", 1) > 0
            for row in results
        ),
        "zero_label_cases": sum(row["relevant_passage_count"] == 0 for row in results),
        "unscored_cases": sum(
            row["relevant_passage_count"] == 0 or row.get("attempts", 1) == 0
            for row in results
        ),
        "total_relevant_passages": relevant,
        "total_relevant_hits": hits,
        "micro_recall_at_5": hits / relevant if relevant and not not_run else None,
        "score_status": "incomplete" if not_run else "complete",
        "attempted_cases": len(results) - not_run,
        "not_run_cases": not_run,
        "attempted_relevant_passages": attempted_relevant,
        "unattempted_relevant_passages": relevant - attempted_relevant,
        "interrupted_cases": sum(
            row.get("execution_status") == "interrupted" for row in results
        ),
        "hard_failure_cases": sum(
            any(kind != "ranking_miss" for kind in row["failure_categories"])
            for row in results
        ),
        "ranking_miss_cases": sum(
            "ranking_miss" in row["failure_categories"] for row in results
        ),
        "runtime_failure_cases": sum(
            any(
                kind in {"runtime_failure", "timeout", "interrupted"}
                for kind in row["failure_categories"]
            )
            for row in results
        ),
        "cases": results,
    }


def paired_comparisons(arms: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    comparisons = []
    for left, right in combinations(ARMS, 2):
        wins = losses = ties = excluded = runtime_pairs = not_run_pairs = 0
        left_cases = arms[left]["cases"]
        right_cases = arms[right]["cases"]
        if [row["case_id"] for row in left_cases] != [
            row["case_id"] for row in right_cases
        ]:
            raise ValueError("Comparison arms do not contain the same cases")
        for a, b in zip(left_cases, right_cases, strict=True):
            if a["relevant_passage_count"] != b["relevant_passage_count"]:
                raise ValueError("Comparison arms changed a scoring denominator")
            if a["relevant_passage_count"] == 0:
                excluded += 1
                continue
            if a.get("attempts", 1) == 0 or b.get("attempts", 1) == 0:
                not_run_pairs += 1
                continue
            if any(
                kind in {"runtime_failure", "timeout", "interrupted"}
                for row in (a, b)
                for kind in row["failure_categories"]
            ):
                runtime_pairs += 1
            if a["recall_at_5"] > b["recall_at_5"]:
                wins += 1
            elif a["recall_at_5"] < b["recall_at_5"]:
                losses += 1
            else:
                ties += 1
        comparisons.append(
            {
                "left": left,
                "right": right,
                "left_wins": wins,
                "left_losses": losses,
                "ties": ties,
                "zero_label_pairs_excluded": excluded,
                "labelled_pairs_with_runtime_failure": runtime_pairs,
                "unattempted_labelled_pairs_excluded": not_run_pairs,
                "comparison_complete": not_run_pairs == 0,
                "no_left_recall_improvement_observed": wins == 0,
            }
        )
    return comparisons


def _validate_rows(rows: Any) -> list[dict[str, Any]]:
    if not isinstance(rows, list) or len(rows) > 5:
        raise ValueError("An arm returned a malformed or oversized result")
    keys = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("An arm returned a malformed passage")
        keys.append((row["document_id"], row["version"], row["citation_location"]))
    if len(set(keys)) != len(keys):
        raise ValueError("An arm returned duplicate passages")
    return cast(list[dict[str, Any]], rows)


def evaluate(
    service: ComparisonService,
    tokens: dict[tuple[str, str], str],
    *,
    configuration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fixture = read_comparison_fixture()
    policies = read_policies(fixture)
    outcomes: dict[str, list[dict[str, Any]]] = {arm: [] for arm in ARMS}
    timing = []
    interrupted_case_id: str | None = None
    for case in fixture["cases"]:
        if interrupted_case_id is not None:
            for arm in ARMS:
                result = assess_case(case, [], policies, 0.0)
                result.update(
                    execution_status="not_run",
                    attempts=0,
                    elapsed_ms=None,
                    elapsed_scope="not_run",
                    recall_at_5=None,
                    error_class=None,
                    not_run_reason="earlier_case_interrupted",
                )
                result["failure_categories"] = [
                    kind
                    for kind in result["failure_categories"]
                    if kind != "ranking_miss"
                ] + ["not_run"]
                outcomes[arm].append(result)
            continue
        context = case["context"]
        started = time.perf_counter()
        error_class: str | None = None
        failure_kind: str | None = None
        returned: dict[str, list[dict[str, Any]]] = {arm: [] for arm in ARMS}
        metadata: dict[str, Any] = {}
        try:
            response = service.compare(
                tokens[(context["org_id"], context["role"])],
                case["query"],
                context["region"],
                limit=5,
                as_of=datetime.fromisoformat(context["as_of"]),
            )
            if configuration is not None and any(
                response.get(key) != value for key, value in configuration.items()
            ):
                raise ValueError("Comparison model/index/ranking configuration changed")
            metadata = {
                key: response[key]
                for key in (
                    "candidate_count",
                    "observed_at",
                    "semantic_index_id",
                    "base_index_id",
                    "model",
                    "model_config_sha256",
                    "index_config_sha256",
                    "ranking_config",
                    "return_count",
                    "encoding_ms",
                )
                if key in response
            }
            if set(response["arms"]) != set(ARMS):
                raise ValueError("Comparison arms differ from the frozen protocol")
            returned = {arm: _validate_rows(response["arms"][arm]) for arm in ARMS}
        except KeyboardInterrupt:
            interrupted_case_id = case["id"]
            error_class = "KeyboardInterrupt"
            failure_kind = "interrupted"
        except Exception as error:
            # Only the exception class is retained; connection URLs or sessions
            # may occur in exception messages and must not enter the report.
            error_class = type(error).__name__
            failure_kind = (
                "timeout" if "timeout" in error_class.lower() else "runtime_failure"
            )
        elapsed_ms = (time.perf_counter() - started) * 1000
        timing.append(
            {
                "case_id": case["id"],
                "shared_snapshot_elapsed_ms": round(elapsed_ms, 3),
                "error_class": error_class,
                "comparison_metadata": metadata,
            }
        )
        for arm in ARMS:
            result = assess_case(case, returned[arm], policies, elapsed_ms)
            result["elapsed_scope"] = "shared_snapshot_not_independent_arm_latency"
            result["attempts"] = 1
            result["execution_status"] = (
                "interrupted"
                if failure_kind == "interrupted"
                else "failed"
                if failure_kind is not None
                else "completed"
            )
            if failure_kind == "interrupted":
                result["failure_categories"] = [
                    kind
                    for kind in result["failure_categories"]
                    if kind != "ranking_miss"
                ]
            result["error_class"] = error_class
            if failure_kind is not None:
                result["failure_categories"].append(failure_kind)
            outcomes[arm].append(result)
    summaries = {arm: summarize_arm(rows) for arm, rows in outcomes.items()}
    return {
        "mode": "frozen_public_development_comparison",
        "query_version": fixture["fixture_version"],
        "query_sha256": "sha256:" + FIXTURE_SHA256,
        "protocol": fixture["comparison_protocol"],
        "expected_configuration": configuration,
        "planned_cases": len(fixture["cases"]),
        "attempted_cases": len(timing),
        "unattempted_cases": len(fixture["cases"]) - len(timing),
        "interrupted": interrupted_case_id is not None,
        "interrupted_case_id": interrupted_case_id,
        "interruption_stage": (
            "comparison" if interrupted_case_id is not None else None
        ),
        "return_count": 5,
        "arms": summaries,
        "paired_recall_comparisons": paired_comparisons(summaries),
        "shared_snapshot_timings": timing,
        "hard_failures_present": any(
            result["hard_failure_cases"] > 0 for result in summaries.values()
        ),
        "generation_status": "not_run",
        "limits": fixture["provenance"]["limitations"],
    }


def run_rehearsal(model_dir: Path) -> dict[str, Any]:
    # Lazy imports keep pure scoring tests independent of local model files.
    from app.retrieval.hybrid import (
        INDEX_CONFIG_SHA256,
        RANKING_CONFIG,
        SEMANTIC_INDEX_ID,
        HybridRetrievalService,
        ingest_semantic,
        prepare_semantic,
    )
    from app.retrieval.semantic import CONFIG_SHA256, MODEL_ID, SemanticEncoder

    if CONFIG_SHA256 != FROZEN_MODEL_CONFIG_SHA256:
        raise ValueError("Model configuration changed after protocol freeze")
    fixture = read_comparison_fixture()
    read_policies(fixture)
    configuration = {
        "model": MODEL_ID,
        "model_config_sha256": CONFIG_SHA256,
        "index_config_sha256": INDEX_CONFIG_SHA256,
        "semantic_index_id": SEMANTIC_INDEX_ID,
        "ranking_config": RANKING_CONFIG,
        "return_count": 5,
    }
    frozen = fixture["comparison_protocol"]
    if (
        RANKING_CONFIG["bm25_k1"] != frozen["bm25"]["k1"]
        or RANKING_CONFIG["bm25_b"] != frozen["bm25"]["b"]
        or RANKING_CONFIG["rrf_constant"] != frozen["rrf_rank_constant"]
    ):
        raise ValueError("Ranking parameters changed after protocol freeze")
    report: dict[str, Any] = {
        "mode": "frozen_public_development_comparison",
        "query_sha256": "sha256:" + FIXTURE_SHA256,
        "protocol": fixture["comparison_protocol"],
        "planned_cases": len(fixture["cases"]),
        "attempted_cases": 0,
        "unattempted_cases": len(fixture["cases"]),
        "execution_status": "failed",
        "generation_status": "not_run",
        "disposable_database_removed": False,
        "model_id": MODEL_ID,
        "semantic_config_sha256": CONFIG_SHA256,
        "model_freeze_change": MODEL_FREEZE_CHANGE,
        "database_image": IMAGE,
    }
    print(
        "Validating the pinned local semantic model; no download is performed.",
        flush=True,
    )
    encoder = SemanticEncoder(model_dir)
    rows = prepare_semantic(encoder, SOURCE)
    print("Semantic passages prepared; creating owned disposable database.", flush=True)
    try:
        with database() as local:
            print("Owned disposable PostgreSQL database ready.", flush=True)
            engine = None
            try:
                migrate(local.url)
                engine = create_engine(
                    local.url,
                    connect_args={
                        "hostaddr": "127.0.0.1",
                        "connect_timeout": 5,
                        "options": "-c statement_timeout=5000 -c lock_timeout=2000",
                    },
                )
                with engine.begin() as connection:
                    imports = import_fixtures(connection, SOURCE)
                    lexical_first = ingest(connection, SOURCE)
                    lexical_repeat = ingest(connection, SOURCE)
                    first = ingest_semantic(connection, rows)
                    second = ingest_semantic(connection, rows)
                    tokens = _seed_lab_sessions(connection)
                    schema = current(connection)
                    version = connection.scalar(
                        text(
                            "SELECT extversion FROM pg_extension WHERE extname='vector'"
                        )
                    )
                idempotent = (
                    lexical_first["inserted"] == 84
                    and lexical_repeat["inserted"] == 0
                    and lexical_repeat["unchanged"] == 84
                    and first["inserted"] == 84
                    and first["unchanged"] == 0
                    and second["inserted"] == 0
                    and second["unchanged"] == 84
                )
                service = HybridRetrievalService(
                    AuthorizationService(SessionStore(engine)), encoder
                )
                comparison = evaluate(service, tokens, configuration=configuration)
                report.update(comparison)
                report.update(
                    {
                        "schema_revision": schema,
                        "pgvector_version": version,
                        "import_counts": imports,
                        "lexical_first_ingestion": lexical_first,
                        "lexical_repeat_ingestion": lexical_repeat,
                        "semantic_first_ingestion": first,
                        "semantic_repeat_ingestion": second,
                        "ingestion_invariants_passed": idempotent,
                        "execution_status": (
                            "passed"
                            if idempotent and not comparison["hard_failures_present"]
                            else "failed"
                        ),
                        "session_source": (
                            "Trusted disposable fixture setup; no Cognito proof"
                        ),
                    }
                )
            except (Exception, KeyboardInterrupt) as error:
                if isinstance(error, KeyboardInterrupt):
                    report["interrupted"] = True
                    report["interruption_stage"] = "database_setup_or_comparison"
                report["error_class"] = type(error).__name__
                report["execution_status"] = "failed"
                report["failure_stage"] = "database_setup_or_comparison"
            finally:
                if engine is not None:
                    engine.dispose()
    except (Exception, KeyboardInterrupt) as error:
        # Preserve already computed arms if owned-container cleanup fails.
        if isinstance(error, KeyboardInterrupt):
            report["interrupted"] = True
            report["cleanup_interrupted"] = True
            if not report.get("interruption_stage"):
                report["interruption_stage"] = "database_cleanup"
        report["execution_status"] = "failed"
        report["cleanup_status"] = "not_confirmed_after_error"
        report["database_lifecycle_error_class"] = type(error).__name__
        return report
    report["disposable_database_removed"] = True
    print("Owned disposable database removed.", flush=True)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, default=ROOT / "qa/models/n13")
    parser.add_argument(
        "--output", type=Path, help="Create a new sanitized result file"
    )
    args = parser.parse_args()
    output = args.output or (
        ROOT / "qa/n13-retrieval" / uuid.uuid4().hex / "result.json"
    )
    if output.exists():
        parser.error("--output exists; preserve the earlier run and choose a new path")
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        # Reserve before expensive work, so a concurrent invocation cannot replace
        # the output. This invocation writes only to its newly created handle.
        handle = output.open("x", encoding="utf-8")
    except OSError as error:
        print(f"Cannot create new result ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
    with handle:
        try:
            report = run_rehearsal(args.model_dir)
        except (Exception, KeyboardInterrupt) as error:
            report = {
                "mode": "frozen_public_development_comparison",
                "execution_status": "failed",
                "error_class": type(error).__name__,
                "failure_stage": "preflight_or_database_creation_or_cleanup",
                "planned_cases": 16,
                "attempted_cases": 0,
                "unattempted_cases": 16,
                "query_sha256": "sha256:" + FIXTURE_SHA256,
                "generation_status": "not_run",
                "disposable_database_removed": False,
                "cleanup_status": "not_confirmed_after_error",
            }
        report["executed_at"] = datetime.now(UTC).isoformat()
        json.dump(report, handle, indent=2, ensure_ascii=True, default=str)
        handle.write("\n")
    print(f"Sanitized comparison saved: {output}", flush=True)
    for arm, summary in report.get("arms", {}).items():
        print(
            f"{arm}: relevant hits {summary['total_relevant_hits']}/"
            f"{summary['total_relevant_passages']}; "
            f"ranking misses {summary['ranking_miss_cases']}; "
            f"hard failures {summary['hard_failure_cases']}"
        )
    print("Public development comparison only. No generated answer or held-out score.")
    if report["execution_status"] != "passed":
        sys.exit(1)


if __name__ == "__main__":
    main()
