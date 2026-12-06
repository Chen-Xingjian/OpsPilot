"""Run the fixed N19 local security matrix without claiming live deployment proof."""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.sprint1_regression import (
    create_output,
    digest,
    execute,
    interruption_handler,
    safe_path,
    source_manifest,
    validate_browser,
    validate_browser_cleanup,
    validate_pytest,
    write_json,
)

from app.db.local import database

ROOT = Path(__file__).resolve().parents[1]
MATRIX = Path("backend/tests/security/n19_matrix.json")
BROWSER_CONFIG = "playwright.security.config.ts"
Record = dict[str, Any]


def load_matrix(root: Path) -> tuple[Record, list[str], list[str]]:
    value = json.loads(safe_path(root / MATRIX, root).read_text())
    if set(value) != {"schema_version", "scope", "scenarios"}:
        raise ValueError("Unknown security matrix fields")
    rows = value["scenarios"]
    if value["schema_version"] != "n19-security-matrix-v1" or not isinstance(
        rows, list
    ):
        raise ValueError("Invalid security matrix")
    if [row.get("id") for row in rows] != [f"S{i:02}" for i in range(1, 25)]:
        raise ValueError("All24 ordered security scenarios are required")
    selectors, titles = set(), set()
    for row in rows:
        if set(row) != {
            "id",
            "title",
            "oracle",
            "components",
            "pytest_selectors",
            "browser_titles",
            "pending_obligations",
        }:
            raise ValueError("Unknown scenario fields")
        if any(
            not isinstance(row[k], str) or not row[k].strip()
            for k in ("title", "oracle")
        ):
            raise ValueError("Each scenario needs its own enforcement oracle")
        for key in (
            "components",
            "pytest_selectors",
            "browser_titles",
            "pending_obligations",
        ):
            if not isinstance(row[key], list) or any(
                not isinstance(item, str) or not item.strip() for item in row[key]
            ):
                raise ValueError("Scenario metadata must be explicit string lists")
        if len(row["pytest_selectors"]) != len(set(row["pytest_selectors"])):
            raise ValueError("Duplicate test selector in a scenario")
        if not row["components"] or not row["pytest_selectors"]:
            raise ValueError("Every scenario requires an enforcing component and test")
        for selector in row["pytest_selectors"]:
            if (
                re.fullmatch(
                    r"backend/tests/(?:unit|database|security)/test_[a-z0-9_]+\.py::test_[a-z0-9_]+",
                    selector,
                )
                is None
            ):
                raise ValueError("Only explicit current test functions are allowed")
            if not safe_path(root / selector.split("::")[0], root).is_file():
                raise ValueError("Selected test source is unavailable")
            selectors.add(selector)
        if len(row["browser_titles"]) != len(set(row["browser_titles"])):
            raise ValueError("Duplicate browser title in a scenario")
        titles.update(row["browser_titles"])
    for identifier in ("S09", "S22", "S24"):
        row = next(row for row in rows if row["id"] == identifier)
        if not row["pending_obligations"]:
            raise ValueError("Absent admin/deployed/cloud proof must remain explicit")
    return value, sorted(selectors), sorted(titles)


def sources(root: Path) -> dict[str, str]:
    values = source_manifest(root)
    for name in (".github/workflows/ci.yml", ".github/workflows/proof.yml"):
        values[name] = digest(safe_path(root / name, root).read_bytes())
    return values


def matched(selector: str, node: str) -> bool:
    return node == selector or node.startswith(selector + "[")


def exact_plan(selectors: list[str], collected: list[str]) -> dict[str, list[str]]:
    if not collected or len(collected) != len(set(collected)):
        raise ValueError("Empty or duplicate collection cannot prove coverage")
    mapping = {s: [n for n in collected if matched(s, n)] for s in selectors}
    if any(not nodes for nodes in mapping.values()):
        raise ValueError("A declared selector collected no cases")
    if set(collected) != {n for nodes in mapping.values() for n in nodes}:
        raise ValueError("An undeclared case was collected")
    return mapping


def phase_status(report: Record, expected: list[str]) -> dict[str, str]:
    result = {}
    for node in expected:
        phases = [p for p in report.get("reports", []) if p.get("nodeid") == node]
        valid = Counter(p.get("when") for p in phases) == Counter(
            ["setup", "call", "teardown"]
        )
        valid = valid and all(
            p.get("outcome") == "passed" and p.get("wasxfail") is None for p in phases
        )
        result[node] = "passed" if valid else "failed_or_missing"
    return result


def verification_environment() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(
            ("PYTEST_", "OPSPILOT_", "AWS_", "LANGCHAIN_", "LANGSMITH_", "OTEL_")
        )
    }


def child_env(output: Path, name: str) -> dict[str, str]:
    return {
        **verification_environment(),
        "PYTHONPATH": os.pathsep.join(
            [str(ROOT / "backend"), str(ROOT), str(ROOT / "scripts")]
        ),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "OPSPILOT_SPRINT1_REPORT": str(output / f"{name}-tests.json"),
    }


def pytest_command(selectors: list[str], *, collect: bool = False) -> list[str]:
    return [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "sprint1_regression",
        "-p",
        "no:cacheprovider",
        "--tb=short",
        "-q",
        *(["--collect-only"] if collect else []),
        *selectors,
    ]


def run(output: Path) -> Record:
    matrix, selectors, titles = load_matrix(ROOT)
    frozen = sources(ROOT)
    summary: Record = {
        "node_id": "N19",
        "started_at": datetime.now(UTC).isoformat(),
        "local_result": "not_completed",
        "hard_security_release_gate": "blocked",
        "owner_acceptance": None,
        "genuine_human_review": None,
        "paid_model_calls": 0,
        "sealed_data_read": False,
        "database_removed": None,
        "browser_status": "not_run",
        "attempt_policy": "One attempt per frozen case; no automatic retries.",
        "scenario_count": 24,
        "scenarios": [],
    }
    write_json(output / "source-freeze.json", {"matrix": matrix, "files": frozen})
    plan: dict[str, list[str]] = {}
    actual: Record = {}
    browser: dict[str, str] = {}
    try:
        print("Collecting declared security cases before execution.", flush=True)
        collection = execute(
            pytest_command(selectors, collect=True),
            cwd=ROOT,
            environment=child_env(output, "collection"),
            output=output,
            name="collection",
            timeout=90,
        )
        raw = json.loads((output / "collection-tests.json").read_text())
        if (
            collection["returncode"]
            or collection["timed_out"]
            or collection["interrupted"]
            or raw.get("collection_errors")
        ):
            raise ValueError("Required security case collection failed")
        plan = exact_plan(selectors, raw["collected"])
        expected = sorted({n for nodes in plan.values() for n in nodes})
        write_json(
            output / "execution-plan.json",
            {
                "version": "n19-local-security-v1",
                "selectors": plan,
                "expected_test_count": len(expected),
                "browser_titles": titles,
                "pytest_timeout_seconds": 600,
                "browser_timeout_seconds": 300,
                "paid_model_budget_usd": "0",
                "retries": 0,
            },
        )
        print(
            f"Frozen {len(expected)} actual Python cases across24scenarios.", flush=True
        )
        local = None
        try:
            print("Preparing one owned local security database.", flush=True)
            with database() as local:
                print(
                    "Owned database ready; running bounded Python checks.", flush=True
                )
                env = child_env(output, "security")
                env["OPSPILOT_TEST_DATABASE_URL"] = local.url
                command = execute(
                    pytest_command(expected),
                    cwd=ROOT,
                    environment=env,
                    output=output,
                    name="security",
                    timeout=600,
                )
        finally:
            if local is not None:
                summary["database_removed"] = not bool(
                    local.docker.run(
                        "container",
                        "ls",
                        "--all",
                        "--filter",
                        "id=" + local.container,
                        "--no-trunc",
                        "--format",
                        "{{.ID}}",
                    )
                )
        actual = json.loads((output / "security-tests.json").read_text())
        summary["python_evidence_valid"] = (
            not command["timed_out"]
            and not command["interrupted"]
            and command["returncode"] in (0, 1)
            and actual.get("exitstatus") == command["returncode"]
            and Counter(actual.get("collected", [])) == Counter(expected)
            and not actual.get("collection_errors")
        )
        try:
            if command["timed_out"] or command["interrupted"]:
                raise ValueError("Timed out or interrupted security command")
            validate_pytest(actual, expected)
            summary["python_status"] = (
                "passed" if command["returncode"] == 0 else "failed"
            )
        except ValueError:
            summary["python_status"] = "failed"
        summary["python_cases"] = len(expected)
        if titles:
            build = execute(
                ["npm", "--prefix", "frontend", "run", "build"],
                cwd=ROOT,
                environment=verification_environment(),
                output=output,
                name="browser-build",
                timeout=120,
            )
            summary["browser_build_status"] = (
                "passed"
                if (
                    build["returncode"] == 0
                    and not build["timed_out"]
                    and not build["interrupted"]
                )
                else "failed"
            )
            if summary["browser_build_status"] != "passed":
                raise ValueError("Current frontend build failed before browser checks")
            print(
                "Running actual local HTTPS browser boundaries and inert rendering.",
                flush=True,
            )
            browser_env = {
                **verification_environment(),
                "PLAYWRIGHT_JSON_OUTPUT_NAME": str(output / "browser-tests.json"),
            }
            browser_command = execute(
                [
                    "bash",
                    "scripts/test-browser.sh",
                    "--config",
                    BROWSER_CONFIG,
                    "--output",
                    str((output / "browser-artifacts").absolute()),
                    "--reporter=json",
                ],
                cwd=ROOT,
                environment=browser_env,
                output=output,
                name="browser",
                timeout=300,
            )
            report = json.loads((output / "browser-tests.json").read_text())
            try:
                if browser_command["timed_out"] or browser_command["interrupted"]:
                    raise ValueError("Timed out or interrupted browser command")
                browser = validate_browser(report, titles)
                validate_browser_cleanup((output / "browser.log").read_text())
                summary["browser_status"] = (
                    "passed" if browser_command["returncode"] == 0 else "failed"
                )
            except ValueError:
                summary["browser_status"] = "failed"
        else:
            raise ValueError("Browser security checks cannot be absent")
    except (Exception, KeyboardInterrupt) as error:
        summary["error_class"] = type(error).__name__
        path = output / "security-tests.json"
        if path.is_file():
            actual = json.loads(path.read_text())
    finally:
        try:
            summary["source_matches_freeze"] = sources(ROOT) == frozen
        except Exception as error:
            summary["source_matches_freeze"] = False
            summary["freeze_error_class"] = type(error).__name__
        statuses = phase_status(actual, [n for nodes in plan.values() for n in nodes])
        for row in matrix["scenarios"]:
            nodes = sorted(
                {n for s in row["pytest_selectors"] for n in plan.get(s, [])}
            )
            observed_pass = bool(nodes) and all(statuses[n] == "passed" for n in nodes)
            observed_pass = observed_pass and all(
                browser.get(t) == "passed" for t in row["browser_titles"]
            )
            evidence_valid = (
                summary.get("python_evidence_valid") is True
                and summary["source_matches_freeze"]
                and (not row["browser_titles"] or summary["browser_status"] == "passed")
            )
            state = (
                "not_verified"
                if not evidence_valid
                else "passed"
                if observed_pass
                else "failed_or_not_run"
            )
            summary["scenarios"].append(
                {
                    "id": row["id"],
                    "local": state,
                    "observed_checks": "passed"
                    if observed_pass
                    else "failed_or_not_run",
                    "python_cases": len(nodes),
                    "browser_cases": len(row["browser_titles"]),
                    "pending_obligations": row["pending_obligations"],
                    "full_scenario": "pending" if row["pending_obligations"] else state,
                }
            )
        passed = all(row["local"] == "passed" for row in summary["scenarios"])
        passed = (
            passed
            and summary.get("python_status") == summary["browser_status"] == "passed"
        )
        passed = (
            passed
            and summary["database_removed"] is True
            and summary["source_matches_freeze"]
        )
        summary["local_result"] = (
            "passed" if passed and "error_class" not in summary else "failed"
        )
        summary["finished_at"] = datetime.now(UTC).isoformat()
        write_json(output / "summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.audit:
        matrix, selectors, titles = load_matrix(ROOT)
        print(
            json.dumps(
                {
                    "scenarios": 24,
                    "test_functions": len(selectors),
                    "browser_tests": len(titles),
                    "full_release_gate": "blocked",
                    "pending": {
                        r["id"]: r["pending_obligations"]
                        for r in matrix["scenarios"]
                        if r["pending_obligations"]
                    },
                },
                indent=2,
            )
        )
        return
    if args.output is None:
        parser.error("Use a new --output directory below project qa")
    try:
        output = create_output(ROOT, args.output)
    except (OSError, ValueError):
        parser.error("Output must be a new ordinary directory below project qa")
    signal.signal(signal.SIGTERM, interruption_handler)
    signal.signal(signal.SIGINT, interruption_handler)
    try:
        summary = run(output)
    except (Exception, KeyboardInterrupt) as error:
        if not (output / "summary.json").exists():
            write_json(
                output / "summary.json",
                {
                    "node_id": "N19",
                    "local_result": "failed",
                    "error_class": type(error).__name__,
                    "hard_security_release_gate": "blocked",
                    "owner_acceptance": None,
                    "scenario_count": 24,
                    "scenarios": [
                        {
                            "id": f"S{i:02}",
                            "local": "failed_or_not_run",
                            "full_scenario": "failed_or_not_run",
                        }
                        for i in range(1, 25)
                    ],
                },
            )
        parser.exit(1, "Security verification failed; retain the output directory.\n")
    print(
        f"Local security result: {summary['local_result']}; "
        "full release gate remains blocked."
    )
    print(f"Retained evidence: {output / 'summary.json'}")
    if summary["database_removed"] is True:
        print("Owned security database removed.")
    raise SystemExit(0 if summary["local_result"] == "passed" else 1)


if __name__ == "__main__":
    main()
