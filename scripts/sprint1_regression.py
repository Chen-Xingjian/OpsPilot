"""Run the frozen Sprint 1 risk matrix and an isolated authorization defect proof.

This module also serves as a small pytest evidence plugin. It never changes the
application workspace, connects to a supplied database, or retries a failed test.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MATRIX = Path("backend/tests/workflows/sprint1_matrix.json")
MUTATION_FILE = Path("backend/app/authz/service.py")
MUTATION_SELECTOR = (
    "backend/tests/database/test_authorization.py::"
    "test_role_never_grants_other_users_objects[order-peer-a-service-a]"
)
OWNER_PREDICATE = "                    m.orders.c.owner_user_id == identity.user_id,\n"
SOURCE_DIRECTORIES = (
    "backend/app",
    "backend/tests",
    "backend/migrations",
    "data/processed/n05",
    "data/policies",
    "data/retrieval",
    "frontend/src",
    "scripts",
    "tests/e2e",
    "tests/tooling",
)
OPTIONAL_SOURCE_DIRECTORIES = ("frontend/public",)
SOURCE_FILES = (
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    ".node-version",
    ".uv-version",
    "alembic.ini",
    "data/__init__.py",
    "data/generate.py",
    "data/validate.py",
)
IGNORED_DIRECTORIES = {"__pycache__", ".pytest_cache", "node_modules"}
TERMINATE_GRACE_SECONDS = 25.0
FINAL_DRAIN_SECONDS = 2.0
FINAL_REAP_SECONDS = 2.0


class RunInterrupted(Exception):
    """A local termination request that must unwind owned resources."""


def interruption_handler(signum: int, frame: object) -> None:
    # A second interrupt must not interrupt resource cleanup already in progress.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    raise RunInterrupted("Regression run interrupted")


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def write_json(path: Path, value: object) -> None:
    """Exclusive creation preserves every prior attempt, including failures."""
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=True)
        stream.write("\n")


def safe_path(path: Path, root: Path) -> Path:
    """Reject traversal and symlink aliases instead of resolving through them."""
    absolute = Path(os.path.abspath(path))
    if not absolute.is_relative_to(root) or absolute == root:
        raise ValueError("Path must be a child of the permitted directory")
    for candidate in (absolute, *absolute.parents):
        if candidate.is_symlink():
            raise ValueError("Symlink paths are not permitted")
        if candidate == root:
            break
    return absolute


def create_output(root: Path, requested: Path | None = None) -> Path:
    default = (
        root
        / "qa/n12-regression"
        / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:12])
    )
    target = requested or default
    if not target.is_absolute():
        target = root / target
    qa = safe_path(root / "qa", root)
    target = safe_path(target, qa)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.mkdir(exist_ok=False)
    return target


def source_manifest(root: Path) -> dict[str, str]:
    """Read only engineering inputs and explicitly public development fixtures."""
    paths: set[Path] = set()
    for name in (*SOURCE_DIRECTORIES, *OPTIONAL_SOURCE_DIRECTORIES):
        directory = safe_path(root / name, root)
        if name in OPTIONAL_SOURCE_DIRECTORIES and not directory.exists():
            continue
        if not directory.is_dir():
            raise ValueError(f"Required source directory is missing: {name}")
        for current, directories, files in os.walk(directory, followlinks=False):
            directories[:] = sorted(
                item for item in directories if item not in IGNORED_DIRECTORIES
            )
            for item in directories:
                safe_path(Path(current) / item, root)
            for name in files:
                path = Path(current) / name
                if path.suffix not in {".pyc", ".pyo"}:
                    paths.add(safe_path(path, root))
    for name in SOURCE_FILES:
        paths.add(safe_path(root / name, root))
    for path in (root / "frontend").iterdir():
        if path.suffix in {".json", ".ts", ".html", ".js"}:
            paths.add(safe_path(path, root))
    return {
        str(path.relative_to(root)): digest(path.read_bytes()) for path in sorted(paths)
    }


def optional_directories(root: Path) -> dict[str, bool]:
    return {
        name: safe_path(root / name, root).is_dir()
        for name in OPTIONAL_SOURCE_DIRECTORIES
    }


def manifest_digest(manifest: dict[str, str]) -> str:
    return digest(
        "".join(f"{path}\0{sha}\n" for path, sha in sorted(manifest.items())).encode()
    )


def load_matrix(root: Path) -> tuple[dict[str, Any], list[str], list[str]]:
    matrix = json.loads(safe_path(root / MATRIX, root).read_text())
    cases = matrix.get("cases")
    if matrix.get("schema_version") != 1 or not isinstance(cases, list):
        raise ValueError("Unsupported regression matrix schema")
    if len(cases) < 10:
        raise ValueError("At least ten explicit business scenario groups are required")
    identifiers: set[str] = set()
    pytest_selectors: list[str] = []
    browser_titles: list[str] = []
    for case in cases:
        for field in ("id", "title", "risk", "oracle", "oracle_basis"):
            if not isinstance(case.get(field), str) or not case[field].strip():
                raise ValueError("Each scenario needs an explicit independent oracle")
        if case["id"] in identifiers:
            raise ValueError("Duplicate scenario identifier")
        identifiers.add(case["id"])
        selected = case.get("pytest_selectors", [])
        titles = case.get("browser_titles", [])
        if not isinstance(selected, list) or not isinstance(titles, list):
            raise ValueError("Selectors must be arrays")
        if not selected and not titles:
            raise ValueError("Each scenario needs an executable check")
        for selector in selected:
            if (
                not isinstance(selector, str)
                or not selector.startswith("backend/tests/database/")
                or "::test_" not in selector
                or ".." in selector
            ):
                raise ValueError("Only explicit database test node IDs are permitted")
            safe_path(root / selector.split("::", 1)[0], root)
        if any(not isinstance(title, str) or not title.strip() for title in titles):
            raise ValueError("Browser titles must be explicit")
        pytest_selectors.extend(selected)
        browser_titles.extend(titles)
    if not pytest_selectors or not browser_titles:
        raise ValueError("Both database and browser checks are required")
    if MUTATION_SELECTOR not in pytest_selectors:
        raise ValueError("The defect probe must also be a frozen normal regression")
    if len(browser_titles) != len(set(browser_titles)):
        raise ValueError("Each browser test must have one scenario assignment")
    return matrix, sorted(set(pytest_selectors)), sorted(browser_titles)


def sanitized(value: str, environment: dict[str, str]) -> str:
    for key in ("OPSPILOT_TEST_DATABASE_URL", "OPSPILOT_DATABASE_URL"):
        secret = environment.get(key)
        if secret:
            value = value.replace(secret, "<owned-local-database>")
            # SQLAlchemy/driver diagnostics can print only the password portion.
            from urllib.parse import urlsplit

            password = urlsplit(secret).password
            if password:
                value = value.replace(password, "<redacted>")
    return value


def execute(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    output: Path,
    name: str,
    timeout: int = 600,
) -> dict[str, Any]:
    """Bound commands, terminate their process group, and retain first outputs."""
    started = datetime.now(UTC).isoformat()
    clock = time.monotonic()
    timed_out = False
    interrupted = False
    output_truncated = False
    group_signal_error: str | None = None
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, _ = process.communicate(timeout=timeout)
    except (subprocess.TimeoutExpired, KeyboardInterrupt, RunInterrupted) as error:
        timed_out = isinstance(error, subprocess.TimeoutExpired)
        interrupted = not timed_out
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError:
            group_signal_error = "PermissionError"
        try:
            stdout, _ = process.communicate(timeout=TERMINATE_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                group_signal_error = "PermissionError"
            try:
                stdout, _ = process.communicate(timeout=FINAL_DRAIN_SECONDS)
            except subprocess.TimeoutExpired as drain_error:
                # A detached descendant can hold the pipe after the owned
                # process group is dead. Preserve available bytes and stop
                # waiting for EOF; never kill an unrelated or guessed PID.
                output_truncated = True
                partial = drain_error.output or b""
                stdout = (
                    partial.decode("utf-8", errors="replace")
                    if isinstance(partial, bytes)
                    else partial
                )
                # An incomplete trailing line could end halfway through a
                # credential, preventing ordinary exact-value redaction.
                if stdout and not stdout.endswith("\n"):
                    stdout = stdout[: stdout.rfind("\n") + 1]
                for pipe in (process.stdin, process.stdout, process.stderr):
                    if pipe is not None:
                        with suppress(OSError):
                            pipe.close()
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=FINAL_REAP_SECONDS)
    with (output / f"{name}.log").open("x", encoding="utf-8") as stream:
        stream.write(sanitized(stdout or "", environment))
    result = {
        "command": command,
        "cwd": str(cwd),
        "started_at": started,
        "elapsed_seconds": round(time.monotonic() - clock, 3),
        "returncode": process.returncode,
        "timed_out": timed_out,
        "interrupted": interrupted,
        "output_truncated": output_truncated,
        "child_reaped": process.returncode is not None,
        "group_signal_error": group_signal_error,
        "log": f"{name}.log",
    }
    write_json(output / f"{name}-command.json", result)
    if interrupted:
        raise RunInterrupted("Regression command interrupted; child group stopped")
    return result


def validate_pytest(
    report: dict[str, Any], expected: list[str], *, expected_defect: bool = False
) -> dict[str, Any]:
    if Counter(report.get("collected", [])) != Counter(expected):
        raise ValueError("Collected tests differ from the frozen exact selectors")
    if report.get("collection_errors"):
        raise ValueError("Collection errors cannot be a behavioral pass")
    records = report.get("reports", [])
    by_id: dict[str, list[dict[str, Any]]] = {node: [] for node in expected}
    for item in records:
        if item.get("nodeid") not in by_id:
            raise ValueError("Unexpected executed test")
        by_id[item["nodeid"]].append(item)
    statuses = {}
    for node, phases in by_id.items():
        if Counter(item["when"] for item in phases) != Counter(
            ["setup", "call", "teardown"]
        ):
            raise ValueError("Missing, repeated, skipped or setup-failed test phases")
        for item in phases:
            if item.get("wasxfail") is not None or item["outcome"] == "skipped":
                raise ValueError("Skipped or expected-failure tests cannot pass")
            if item["when"] != "call" and item["outcome"] != "passed":
                raise ValueError("Fixture failures cannot prove a behavior defect")
        call = next(item for item in phases if item["when"] == "call")
        if expected_defect:
            failure_lines = call.get("failure", "").strip().splitlines()
            intended_failure = bool(
                failure_lines
                and failure_lines[-1].split()
                == ["E", "Failed:", "DID", "NOT", "RAISE", "AuthzError"]
            )
            if (
                len(expected) != 1
                or call["outcome"] != "failed"
                or not intended_failure
                or report.get("exitstatus") != 1
            ):
                raise ValueError("Mutant must fail the intended access-denial oracle")
            statuses[node] = "expected_behavior_defect_detected"
        else:
            if call["outcome"] != "passed" or report.get("exitstatus") != 0:
                raise ValueError("A required regression did not pass")
            statuses[node] = "passed"
    if not statuses:
        raise ValueError("An empty suite cannot pass")
    return statuses


def validate_browser(report: dict[str, Any], expected: list[str]) -> dict[str, str]:
    results: dict[str, str] = {}

    def visit(suite: dict[str, Any]) -> None:
        for spec in suite.get("specs", []):
            title = spec.get("title")
            if title not in expected or title in results:
                raise ValueError("Unexpected or duplicated browser test")
            tests = spec.get("tests", [])
            if len(tests) != 1:
                raise ValueError("Exactly one browser project result is required")
            test = tests[0]
            attempts = test.get("results", [])
            if (
                test.get("expectedStatus") != "passed"
                or test.get("status") != "expected"
                or len(attempts) != 1
                or attempts[0].get("status") != "passed"
                or attempts[0].get("retry") != 0
                or attempts[0].get("errors")
            ):
                raise ValueError("Browser failure, skip or retry cannot pass")
            results[title] = "passed"
        for nested in suite.get("suites", []):
            visit(nested)

    if report.get("errors"):
        raise ValueError("Browser runner errors cannot pass")
    visit(report)
    if set(results) != set(expected) or not results:
        raise ValueError("Browser results differ from the frozen title matrix")
    return results


def validate_browser_cleanup(log: str) -> None:
    """A successful test exit cannot erase a server teardown failure."""
    for failure in ("cleanup failed for disposable database", "local workbench failed"):
        if failure in log.lower():
            raise ValueError("Browser server cleanup or lifecycle reported a failure")


def execute_pytest(
    root: Path,
    selectors: list[str],
    output: Path,
    name: str,
    environment: dict[str, str],
    *,
    expected_defect: bool = False,
) -> dict[str, Any]:
    report_path = output / f"{name}-tests.json"
    env = {
        **environment,
        "PYTHONPATH": os.pathsep.join(
            [str(root / "backend"), str(root), str(ROOT / "scripts")]
        ),
        "OPSPILOT_SPRINT1_REPORT": str(report_path),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }
    command = execute(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "sprint1_regression",
            "-p",
            "no:cacheprovider",
            "-c",
            str(root / "pyproject.toml"),
            "--tb=short",
            "-q",
            *selectors,
        ],
        cwd=root,
        environment=env,
        output=output,
        name=name,
    )
    if command["timed_out"] or not report_path.is_file():
        raise ValueError("Test execution did not produce a complete result")
    report = json.loads(report_path.read_text())
    statuses = validate_pytest(report, selectors, expected_defect=expected_defect)
    if command["returncode"] != (1 if expected_defect else 0):
        raise ValueError("Test process exit does not match its evidence")
    expected_module = root / MUTATION_FILE
    module = report.get("authorization_module", {})
    if module.get("path") != str(expected_module.resolve()) or module.get(
        "sha256"
    ) != digest(expected_module.read_bytes()):
        raise ValueError("The executed authorization module was not the intended copy")
    return {"command": command, "results": statuses, "authorization_module": module}


def demonstrate_defect(
    root: Path, output: Path, environment: dict[str, str], manifest: dict[str, str]
) -> dict[str, Any]:
    original = (root / MUTATION_FILE).read_text()
    if original.count(OWNER_PREDICATE) != 1:
        raise ValueError("The bounded owner-predicate mutation no longer matches")
    result: dict[str, Any] = {
        "selector": MUTATION_SELECTOR,
        "mutation": "Remove exactly the order owner-user predicate in a private copy",
        "workspace_sha256_before": digest(original.encode()),
    }
    result["baseline"] = execute_pytest(
        root, [MUTATION_SELECTOR], output, "defect-baseline", environment
    )
    with tempfile.TemporaryDirectory(prefix="n12-defect-", dir=output) as directory:
        copy = Path(directory)
        for relative, expected_hash in manifest.items():
            if not (
                relative.startswith(("backend/", "data/"))
                or relative in {"pyproject.toml", "alembic.ini"}
            ):
                continue
            source = root / relative
            data = source.read_bytes()
            if digest(data) != expected_hash:
                raise ValueError("Source changed after the pre-run freeze")
            destination = copy / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        changed = copy / MUTATION_FILE
        changed.write_text(original.replace(OWNER_PREDICATE, "", 1))
        result["mutant_sha256"] = digest(changed.read_bytes())
        result["mutant"] = execute_pytest(
            copy,
            [MUTATION_SELECTOR],
            output,
            "defect-mutant",
            environment,
            expected_defect=True,
        )
    result["private_copy_removed"] = not copy.exists()
    result["restored_baseline"] = execute_pytest(
        root, [MUTATION_SELECTOR], output, "defect-restored", environment
    )
    result["workspace_sha256_after"] = digest((root / MUTATION_FILE).read_bytes())
    if result["workspace_sha256_after"] != result["workspace_sha256_before"]:
        raise ValueError("Application workspace changed during the defect proof")
    result["result"] = "behavior_defect_detected_without_workspace_mutation"
    write_json(output / "defect-proof.json", result)
    return result


def run(root: Path, output: Path) -> dict[str, Any]:
    from app.db.local import IMAGE, database

    matrix, selectors, titles = load_matrix(root)
    manifest = source_manifest(root)
    environment = dict(os.environ)
    # Never accept an ambient shared database, pytest override or remote API config.
    for key in list(environment):
        if key.startswith("OPSPILOT_") or key in {
            "PYTEST_ADDOPTS",
            "PYTEST_PLUGINS",
            "PYTEST_CURRENT_TEST",
            "PLAYWRIGHT_JSON_OUTPUT_NAME",
        }:
            environment.pop(key)
    freeze: dict[str, Any] = {
        "schema_version": 1,
        "started_at": datetime.now(UTC).isoformat(),
        "source_revision": "sha256:" + manifest_digest(manifest),
        "files": manifest,
        "optional_source_directories": optional_directories(root),
        "matrix": matrix,
        "pytest_selectors": selectors,
        "browser_titles": titles,
        "configuration": {
            "retry_count": 0,
            "pytest_timeout_seconds": 600,
            "browser_timeout_seconds": 600,
            "database_image": IMAGE,
            "database_target": "fresh owned local Unix-socket Docker instance only",
            "defect_selector": MUTATION_SELECTOR,
            "defect_original_predicate": OWNER_PREDICATE.strip(),
        },
        "runtime": {
            "python": platform.python_version(),
            "executable": sys.executable,
            "platform": platform.platform(),
            "node": subprocess.check_output(["node", "--version"], text=True).strip(),
            "npm": subprocess.check_output(["npm", "--version"], text=True).strip(),
        },
    }
    freeze["configuration_sha256"] = digest(
        json.dumps(freeze["configuration"], sort_keys=True).encode()
    )
    freeze["selectors_sha256"] = digest(
        json.dumps({"pytest": selectors, "browser": titles}, sort_keys=True).encode()
    )
    write_json(output / "freeze.json", freeze)
    package = json.loads((root / "frontend/package.json").read_text())
    if (
        platform.python_version() != (root / ".python-version").read_text().strip()
        or freeze["runtime"]["node"]
        != "v" + (root / ".node-version").read_text().strip()
        or freeze["runtime"]["npm"] != package["engines"]["npm"]
    ):
        raise ValueError("Runtime versions differ from the frozen project pins")
    print(
        f"Frozen {len(matrix['cases'])} business scenario groups: {output}", flush=True
    )
    with database() as local:
        write_json(output / "database.json", {"image": IMAGE, "server": local.version})
        env = {**environment, "OPSPILOT_TEST_DATABASE_URL": local.url}
        database_results = execute_pytest(root, selectors, output, "database", env)
        print(f"Database: {len(database_results['results'])} tests passed.", flush=True)
        defect = demonstrate_defect(root, output, env, manifest)
        print(
            "Isolated defect detected; original source baseline passed again.",
            flush=True,
        )
    write_json(output / "database-cleanup.json", {"owned_database_removed": True})
    browser_path = output / "browser.json"
    command = execute(
        [
            "bash",
            "scripts/test-browser.sh",
            "--config",
            str(root / "frontend/playwright.config.ts"),
            "--reporter=json",
            "--output",
            str(output / "browser-artifacts"),
        ],
        cwd=root,
        environment={
            **environment,
            "PLAYWRIGHT_JSON_OUTPUT_NAME": str(browser_path),
            "OPSPILOT_BROWSER_EVIDENCE_DIR": str(output / "browser-evidence"),
        },
        output=output,
        name="browser",
    )
    if command["returncode"] or command["timed_out"] or not browser_path.is_file():
        raise ValueError("Browser execution did not complete successfully")
    validate_browser_cleanup((output / "browser.log").read_text())
    browser_results = validate_browser(json.loads(browser_path.read_text()), titles)
    print(f"Browser: {len(browser_results)} tests passed without retries.", flush=True)
    after = source_manifest(root)
    if (
        after != manifest
        or optional_directories(root) != freeze["optional_source_directories"]
    ):
        write_json(output / "changed-inputs.json", {"before": manifest, "after": after})
        raise ValueError("Inputs changed after the pre-run freeze")
    cases = [
        {
            "id": case["id"],
            "title": case["title"],
            "oracle": case["oracle"],
            "pytest": {
                node: database_results["results"][node]
                for node in case["pytest_selectors"]
            },
            "browser": {
                title: browser_results[title] for title in case["browser_titles"]
            },
            "result": "passed",
        }
        for case in matrix["cases"]
    ]
    return {
        "result": "automated_regressions_passed",
        "source_revision": freeze["source_revision"],
        "finished_at": datetime.now(UTC).isoformat(),
        "source_unchanged": True,
        "scenario_group_count": len(cases),
        "pytest_count": len(database_results["results"]),
        "browser_count": len(browser_results),
        "defect_proof": defect["result"],
        "cases": cases,
        "human_acceptance": "pending",
        "independent_human_review": "pending",
        "live_identity_provider_proof": "not_run",
        "model_generation_evaluation": "not_run",
        "retry_policy": "No retries; every attempt retains a separate directory",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, help="A new directory strictly beneath qa"
    )
    args = parser.parse_args()
    try:
        output = create_output(ROOT, args.output)
    except (OSError, ValueError):
        parser.exit(2, "Output must be a new ordinary directory beneath project qa.\n")
    signal.signal(signal.SIGTERM, interruption_handler)
    signal.signal(signal.SIGINT, interruption_handler)
    try:
        summary = run(ROOT, output)
    except Exception as error:
        write_json(
            output / "summary.json",
            {
                "result": "failed",
                "failure_type": type(error).__name__,
                "message": (
                    str(error)
                    if isinstance(error, (ValueError, RunInterrupted))
                    else "A step failed; inspect retained command and test records."
                ),
                "human_acceptance": "pending",
            },
        )
        parser.exit(
            1, f"Sprint 1 regression failed. First results retained: {output}\n"
        )
    write_json(output / "summary.json", summary)
    print(
        f"All {summary['scenario_group_count']} scenario groups passed: "
        f"{output / 'summary.json'}"
    )
    print("Human review, owner acceptance and real identity proof remain separate.")


# Pytest invokes these hooks only in explicitly selected child processes.
_collected: list[str] = []
_reports: list[dict[str, Any]] = []
_collection_errors: list[str] = []


def pytest_collection_finish(session: Any) -> None:
    _collected.extend(item.nodeid for item in session.items)


def pytest_collectreport(report: Any) -> None:
    if report.failed:
        _collection_errors.append(sanitized(str(report.longrepr), dict(os.environ)))


def pytest_runtest_logreport(report: Any) -> None:
    _reports.append(
        {
            "nodeid": report.nodeid,
            "when": report.when,
            "outcome": report.outcome,
            "wasxfail": getattr(report, "wasxfail", None),
            "duration_seconds": report.duration,
            "failure": sanitized(str(report.longrepr or ""), dict(os.environ)),
        }
    )


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    path = os.environ.get("OPSPILOT_SPRINT1_REPORT")
    if not path:
        return
    module = sys.modules.get("app.authz.service")
    source = Path(module.__file__).resolve() if module and module.__file__ else None
    write_json(
        Path(path),
        {
            "collected": _collected,
            "collection_errors": _collection_errors,
            "reports": _reports,
            "exitstatus": int(exitstatus),
            "authorization_module": (
                {"path": str(source), "sha256": digest(source.read_bytes())}
                if source
                else None
            ),
        },
    )


if __name__ == "__main__":
    main()
