"""Falsify N19 evidence accounting with isolated reports, never security outcomes."""

import copy
import json
import signal
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from scripts import security_regression as runner

FIRST = "backend/tests/security/test_sample.py::test_boundary"
SECOND = "backend/tests/security/test_sample.py::test_boundary_other"
BROWSER = "a separately required browser boundary"
Record = dict[str, Any]


def matrix() -> Record:
    return {
        "schema_version": "n19-security-matrix-v1",
        "scope": "Test-only report accounting, not application-security proof",
        "scenarios": [
            {
                "id": f"S{i:02}",
                "title": f"Boundary {i}",
                "oracle": "A required test executes without skip or retry.",
                "components": ["test-only-enforcement"],
                "pytest_selectors": [FIRST if i < 24 else SECOND],
                "browser_titles": [BROWSER] if i == 22 else [],
                "pending_obligations": ["Independent live proof remains pending"]
                if i in (9, 22, 24)
                else [],
            }
            for i in range(1, 25)
        ],
    }


def write_matrix(root: Path, value: Record) -> None:
    path = root / runner.MATRIX
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    (root / "backend/tests/security/test_sample.py").write_text("# Test-only source\n")


def passing_report(nodes: list[str] | None = None) -> Record:
    selected = [FIRST, SECOND] if nodes is None else nodes
    return {
        "collected": selected,
        "collection_errors": [],
        "exitstatus": 0,
        "reports": [
            {"nodeid": node, "when": phase, "outcome": "passed", "wasxfail": None}
            for node in selected
            for phase in ("setup", "call", "teardown")
        ],
    }


def browser_report() -> Record:
    return {
        "errors": [],
        "suites": [
            {
                "specs": [
                    {
                        "title": BROWSER,
                        "tests": [
                            {
                                "expectedStatus": "passed",
                                "status": "expected",
                                "results": [
                                    {"status": "passed", "retry": 0, "errors": []}
                                ],
                            }
                        ],
                    }
                ]
            }
        ],
    }


def test_actual_matrix_keeps_all_security_obligations_and_explicit_tests() -> None:
    value, selectors, titles = runner.load_matrix(runner.ROOT)
    assert [r["id"] for r in value["scenarios"]] == [f"S{i:02}" for i in range(1, 25)]
    assert selectors and titles
    assert all(
        r["oracle"] and r["components"] and r["pytest_selectors"]
        for r in value["scenarios"]
    )
    assert all(value["scenarios"][i - 1]["pending_obligations"] for i in (9, 22, 24))
    assert all(
        len(r["pytest_selectors"]) == len(set(r["pytest_selectors"]))
        for r in value["scenarios"]
    )


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "duplicate_id",
        "reordered",
        "blank_oracle",
        "no_component",
        "no_test",
        "duplicate_test",
        "glob_selector",
        "undeclared_field",
        "s09",
        "s22",
        "s24",
    ],
)
def test_incomplete_or_ambiguous_mapping_is_rejected(
    tmp_path: Path, change: str
) -> None:
    value = matrix()
    row = value["scenarios"][0]
    if change == "missing":
        value["scenarios"].pop()
    elif change == "duplicate_id":
        value["scenarios"][-1]["id"] = "S23"
    elif change == "reordered":
        value["scenarios"].reverse()
    elif change == "blank_oracle":
        row["oracle"] = " "
    elif change == "no_component":
        row["components"] = []
    elif change == "no_test":
        row["pytest_selectors"] = []
    elif change == "duplicate_test":
        row["pytest_selectors"] *= 2
    elif change == "glob_selector":
        row["pytest_selectors"] = ["backend/tests/security/test_sample.py"]
    elif change == "undeclared_field":
        row["waive_failure"] = True
    else:
        value["scenarios"][int(change[1:]) - 1]["pending_obligations"] = []
    write_matrix(tmp_path, value)
    with pytest.raises(ValueError):
        runner.load_matrix(tmp_path)


def test_parameter_expansion_does_not_match_similarly_named_test() -> None:
    collected = [FIRST + "[actor-a]", FIRST + "[actor-b]", SECOND]
    assert runner.exact_plan([FIRST, SECOND], collected) == {
        FIRST: collected[:2],
        SECOND: [SECOND],
    }
    assert not runner.matched(FIRST, SECOND)


@pytest.mark.parametrize(
    "collected",
    [
        [],
        [FIRST, FIRST],
        [FIRST],
        [FIRST, SECOND, SECOND + "_undeclared"],
    ],
)
def test_missing_duplicate_or_undeclared_collections_cannot_become_a_plan(
    collected: list[str],
) -> None:
    with pytest.raises(ValueError):
        runner.exact_plan([FIRST, SECOND], collected)


@pytest.mark.parametrize(
    "change",
    [
        "setup_failed",
        "teardown_failed",
        "call_failed",
        "skipped",
        "xfail",
        "xpass",
        "missing_call",
        "duplicate_phase",
        "missing_test",
    ],
)
def test_phase_accounting_cannot_promote_incomplete_or_expected_failure(
    change: str,
) -> None:
    report = passing_report([FIRST])
    if change == "setup_failed":
        report["reports"][0]["outcome"] = "failed"
    elif change == "teardown_failed":
        report["reports"][2]["outcome"] = "failed"
    elif change == "call_failed":
        report["reports"][1]["outcome"] = "failed"
    elif change in ("skipped", "xfail"):
        report["reports"][1]["outcome"] = "skipped"
        if change == "xfail":
            report["reports"][1]["wasxfail"] = "expected defect"
    elif change == "xpass":
        report["reports"][1]["wasxfail"] = "unexpected pass is not a required pass"
    elif change == "missing_call":
        report["reports"].pop(1)
    elif change == "duplicate_phase":
        report["reports"].append(copy.deepcopy(report["reports"][1]))
    else:
        report["reports"] = []
    assert runner.phase_status(report, [FIRST]) == {FIRST: "failed_or_missing"}


def test_phase_accounting_requires_all_three_actual_passing_phases() -> None:
    assert runner.phase_status(passing_report(), [FIRST, SECOND]) == {
        FIRST: "passed",
        SECOND: "passed",
    }


@pytest.mark.parametrize(
    "variable",
    [
        "PYTEST_ADDOPTS",
        "PYTEST_PLUGINS",
        "OPSPILOT_TEST_DATABASE_URL",
        "OPSPILOT_ENV",
        "AWS_PROFILE",
        "AWS_ACCESS_KEY_ID",
        "LANGCHAIN_TRACING_V2",
        "LANGSMITH_API_KEY",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
    ],
)
def test_child_configuration_cannot_inherit_test_overrides_or_live_activation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
) -> None:
    monkeypatch.setenv(variable, "untrusted-ambient-value")
    environment = runner.child_env(tmp_path, "probe")
    assert variable not in environment
    assert environment["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    assert environment["OPSPILOT_SPRINT1_REPORT"] == str(tmp_path / "probe-tests.json")


class IsolatedRun:
    """Exercise the actual runner state machine using child report stand-ins."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.output = root / "output"
        self.output.mkdir()
        self.collection = passing_report()
        self.python = passing_report()
        self.browser = browser_report()
        self.executed: list[str] = []
        self.interrupt: str | None = None
        self.bad_json = False
        self.database_opened = False
        self.source_reads = 0
        self.source_fault: str | None = None
        self.timed_out: str | None = None
        self.reported_interrupted: str | None = None
        self.returncode: dict[str, int] = {}
        monkeypatch.setattr(runner, "ROOT", root)
        monkeypatch.setattr(
            runner, "load_matrix", lambda root: (matrix(), [FIRST, SECOND], [BROWSER])
        )
        monkeypatch.setattr(runner, "sources", self.sources)
        monkeypatch.setattr(runner, "execute", self.execute)
        monkeypatch.setattr(runner, "database", self.database)

    def sources(self, root: Path) -> dict[str, str]:
        self.source_reads += 1
        if (
            self.source_fault == "initial"
            or self.source_fault == "final"
            and self.source_reads > 1
        ):
            raise ValueError("Synthetic source freeze failure")
        return {
            "source.py": "changed"
            if self.source_fault == "changed" and self.source_reads > 1
            else "frozen"
        }

    @contextmanager
    def database(self) -> Iterator[Any]:
        self.database_opened = True
        yield SimpleNamespace(
            url="postgresql://owned-test-only",
            container="owned-container",
            docker=SimpleNamespace(run=lambda *args: ""),
        )

    def execute(self, command: list[str], **options: Any) -> Record:
        name = options["name"]
        output = options["output"]
        self.executed.append(name)
        reports = {
            "collection": self.collection,
            "security": self.python,
            "browser": self.browser,
        }
        if name != "browser-build":
            report = reports[name]
            if self.bad_json and name == "security":
                (output / f"{name}-tests.json").write_text("truncated invalid JSON")
            else:
                (output / f"{name}-tests.json").write_text(json.dumps(report))
        (output / f"{name}.log").write_text("Local test-only completion\n")
        if self.interrupt == name:
            raise KeyboardInterrupt()
        return {
            "returncode": self.returncode.get(name, 0),
            "timed_out": self.timed_out == name,
            "interrupted": self.reported_interrupted == name,
        }


def preserved_denominator(summary: Record) -> None:
    assert summary["scenario_count"] == 24
    assert [r["id"] for r in summary["scenarios"]] == [f"S{i:02}" for i in range(1, 25)]
    assert summary["hard_security_release_gate"] == "blocked"
    assert summary["owner_acceptance"] is None


def test_complete_local_report_does_not_pass_live_or_owner_gates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    isolated = IsolatedRun(tmp_path, monkeypatch)
    summary = runner.run(isolated.output)
    preserved_denominator(summary)
    assert summary["local_result"] == "passed"
    assert all(
        row["local"] == row["observed_checks"] == "passed"
        for row in summary["scenarios"]
    )
    assert all(
        summary["scenarios"][i - 1]["full_scenario"] == "pending" for i in (9, 22, 24)
    )
    assert summary["genuine_human_review"] is None


@pytest.mark.parametrize(
    "change", ["missing", "duplicate", "undeclared", "collection_error"]
)
def test_collection_failure_cannot_start_database_or_omit_scenarios(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    isolated = IsolatedRun(tmp_path, monkeypatch)
    if change == "missing":
        isolated.collection["collected"].pop()
    elif change == "duplicate":
        isolated.collection["collected"].append(FIRST)
    elif change == "undeclared":
        isolated.collection["collected"].append(SECOND + "_extra")
    else:
        isolated.collection["collection_errors"] = ["synthetic collection failure"]
    summary = runner.run(isolated.output)
    preserved_denominator(summary)
    assert summary["local_result"] == "failed"
    assert not isolated.database_opened
    assert all(row["local"] == "not_verified" for row in summary["scenarios"])
    assert all(
        row["observed_checks"] == "failed_or_not_run" for row in summary["scenarios"]
    )


@pytest.mark.parametrize("phase", ["setup", "call", "teardown"])
def test_one_failed_required_phase_blocks_the_actual_runner_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
) -> None:
    isolated = IsolatedRun(tmp_path, monkeypatch)
    next(
        row
        for row in isolated.python["reports"]
        if row["nodeid"] == SECOND and row["when"] == phase
    )["outcome"] = "failed"
    summary = runner.run(isolated.output)
    preserved_denominator(summary)
    assert summary["local_result"] == "failed"
    assert summary["scenarios"][-1]["local"] == "failed_or_not_run"


@pytest.mark.parametrize("fault", ["changed", "final"])
def test_source_drift_or_failed_final_freeze_cannot_pass(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    isolated = IsolatedRun(tmp_path, monkeypatch)
    isolated.source_fault = fault
    summary = runner.run(isolated.output)
    preserved_denominator(summary)
    assert summary["source_matches_freeze"] is False
    assert summary["local_result"] == "failed"
    assert all(row["local"] == "not_verified" for row in summary["scenarios"])
    assert all(row["observed_checks"] == "passed" for row in summary["scenarios"])
    assert not any(row["full_scenario"] == "passed" for row in summary["scenarios"])


@pytest.mark.parametrize("step", ["collection", "security", "browser"])
def test_a_timeout_never_passes_even_if_the_report_and_exit_code_look_successful(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    isolated = IsolatedRun(tmp_path, monkeypatch)
    isolated.timed_out = step
    summary = runner.run(isolated.output)
    preserved_denominator(summary)
    assert summary["local_result"] == "failed"
    if step in ("collection", "security"):
        assert all(row["local"] == "not_verified" for row in summary["scenarios"])
        assert not any(row["full_scenario"] == "passed" for row in summary["scenarios"])
    if step == "security":
        assert all(row["observed_checks"] == "passed" for row in summary["scenarios"])


def test_interruption_preserves_partial_phases_and_all_twenty_four_slots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    isolated = IsolatedRun(tmp_path, monkeypatch)
    isolated.interrupt = "security"
    isolated.python = passing_report([FIRST])
    summary = runner.run(isolated.output)
    preserved_denominator(summary)
    assert summary["local_result"] == "failed"
    assert all(row["local"] == "not_verified" for row in summary["scenarios"])
    assert summary["scenarios"][-1]["observed_checks"] == "failed_or_not_run"
    assert summary["database_removed"] is True
    assert summary["browser_status"] == "not_run"
    retained = json.loads((isolated.output / "security-tests.json").read_text())
    assert retained["collected"] == [FIRST]


@pytest.mark.parametrize("fault", ["initial", "malformed_report"])
def test_top_level_failure_retains_denominator_and_never_returns_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    isolated = IsolatedRun(tmp_path, monkeypatch)
    if fault == "initial":
        isolated.source_fault = fault
    else:
        isolated.bad_json = True
    monkeypatch.setattr(sys, "argv", ["security-regression", "--output", "qa/attempt"])
    monkeypatch.setattr(signal, "signal", lambda *args: None)
    with pytest.raises(SystemExit) as stopped:
        runner.main()
    assert stopped.value.code == 1
    summary = json.loads((tmp_path / "qa/attempt/summary.json").read_text())
    preserved_denominator(summary)
    assert summary["local_result"] == "failed"


@pytest.mark.parametrize("fault", ["failed", "timed_out", "interrupted"])
def test_browser_cannot_use_stale_assets_after_a_failed_or_incomplete_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    isolated = IsolatedRun(tmp_path, monkeypatch)
    if fault == "failed":
        isolated.returncode["browser-build"] = 1
    elif fault == "timed_out":
        isolated.timed_out = "browser-build"
    else:
        isolated.reported_interrupted = "browser-build"
    summary = runner.run(isolated.output)
    preserved_denominator(summary)
    assert "browser-build" in isolated.executed
    assert "browser" not in isolated.executed
    assert summary["local_result"] == "failed"
    assert summary["browser_status"] == "not_run"


def test_browser_artifacts_use_run_owned_output_and_preserve_older_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    isolated = IsolatedRun(tmp_path, monkeypatch)
    legacy = tmp_path / "qa/n19-browser-results"
    legacy.mkdir(parents=True)
    original = legacy / ".last-run.json"
    original.write_text("Retained earlier browser result.\n")
    commands: list[list[str]] = []
    execute = isolated.execute

    def browser_command(command: list[str], **options: Any) -> Record:
        if options["name"] == "browser":
            commands.append(list(command))
            # Simulate the output selection boundary, not browser security behavior.
            selected = (
                Path(command[command.index("--output") + 1])
                if "--output" in command
                else legacy
            )
            selected.mkdir(parents=True, exist_ok=True)
            (selected / ".last-run.json").write_text("New synthetic browser result.\n")
        return execute(command, **options)

    monkeypatch.setattr(runner, "execute", browser_command)
    summary = runner.run(isolated.output)
    assert summary["local_result"] == "passed"
    assert len(commands) == 1
    command = commands[0]
    selected = Path(command[command.index("--output") + 1])
    assert selected.is_absolute()
    assert selected == isolated.output / "browser-artifacts"
    assert str(legacy) not in command
    assert (
        selected / ".last-run.json"
    ).read_text() == "New synthetic browser result.\n"
    assert original.read_text() == "Retained earlier browser result.\n"
    assert command[command.index("--config") + 1] == runner.BROWSER_CONFIG
    assert "--reporter=json" in command
    preserved_denominator(summary)
