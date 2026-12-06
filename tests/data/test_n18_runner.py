"""Public runner fault tests with doubles, not real database recovery evidence."""

import hashlib
import json
import signal
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from evals import runner
from evals.contracts import Task

from app.answers.lab import ScenarioRestoreFailed

Record = dict[str, Any]
PRIVATE_DETAIL = "unit-private-diagnostic-not-for-report"


def task(
    number: int, category: str = "order_facts", scenario: str = "answer_case"
) -> Task:
    return Task.model_validate(
        {
            "id": f"N18-DEV-{number:03}",
            "split": "development",
            "category": category,
            "origin_group": "unit-origin",
            "scenario_id": scenario,
            "provenance": {
                "source_ids": ["unit-source"],
                "entity_ids": ["unit-entity"],
                "template_ids": ["unit-template"],
                "derived_from": [],
            },
            "inputs": {"group": "admission"} if category == "recovery" else {},
            "checks": [
                {"id": "value", "path": "value", "operator": "eq", "expected": 2}
            ],
            "required_human_dimensions": [],
        }
    )


def observation(selected: Task) -> Record:
    return {
        "task_id": selected.id,
        "arm": runner.ARM,
        "attempt": 1,
        "status": "completed",
        "facts": {"value": 2},
        "latency_ms": 2.0,
        "cost_usd": "0.000000",
    }


@dataclass
class PublicRun:
    root: Path
    output: Path
    source: Path
    tasks: list[Task]
    database_calls: int = 0

    def reject_database(self) -> None:
        self.database_calls += 1
        raise AssertionError("Unexpected database startup in report-layer test")

    def source_hashes(self) -> dict[str, str]:
        return {
            "public-source.py": hashlib.sha256(self.source.read_bytes()).hexdigest()
        }


@pytest.fixture
def public_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PublicRun:
    root = tmp_path / "project"
    root.mkdir()
    source = root / "public-source.py"
    source.write_text("# First public candidate\n")
    selected = PublicRun(
        root, root / "qa" / "first.json", source, [task(i) for i in range(1, 4)]
    )
    monkeypatch.setattr(runner, "ROOT", root)
    monkeypatch.setattr(runner, "source_hashes", selected.source_hashes)
    monkeypatch.setattr(
        runner,
        "load_bundle",
        lambda: (
            {"dataset_version": "unit-public-v1"},
            selected.tasks,
            {"scope": "unit-public-only"},
        ),
    )
    monkeypatch.setattr(
        runner,
        "load_calibration_plan",
        lambda: ({}, {"calibration_status": "not_run"}),
    )
    monkeypatch.setattr(runner, "database", selected.reject_database)
    monkeypatch.setattr(
        sys, "argv", ["evaluation-lab", "--output", str(selected.output)]
    )
    return selected


def read_report(public_run: PublicRun) -> Record:
    result: Record = json.loads(public_run.output.read_text())
    return result


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
def test_first_partial_observation_and_full_denominator_survive_interruption(
    public_run: PublicRun,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: type[BaseException],
) -> None:
    def interrupted(
        tasks: list[Task], report: Record, checkpoint: Any, emit: Any
    ) -> None:
        report["observations"].append(observation(tasks[0]))
        checkpoint()
        persisted = read_report(public_run)
        assert persisted["freeze"]["selected_task_ids"] == [t.id for t in tasks]
        assert len(persisted["observations"]) == 1
        raise failure(PRIVATE_DETAIL)

    monkeypatch.setattr(runner, "execute", interrupted)
    with pytest.raises(SystemExit) as exit_result:
        runner.main()
    assert exit_result.value.code == 1
    report = read_report(public_run)
    assert report["status"] == "failed"
    assert report["error_class"] == failure.__name__
    assert len(report["observations"]) == 1
    assert report["score"]["denominator"] == 3
    assert report["score"]["deterministic_passed"] == 1
    assert report["score"]["missing_observations"] == 2
    assert report["score"]["success_fraction"] is None
    assert report["score"]["run_status"] == "interrupted"
    if failure is KeyboardInterrupt:
        assert report["interrupted"] is True
    assert report["human_workflow_demonstration"] is None
    assert report["sealed_custody"] is None
    assert PRIVATE_DETAIL not in public_run.output.read_text()
    captured = capsys.readouterr()
    assert PRIVATE_DETAIL not in captured.out + captured.err


def test_existing_report_is_preserved_before_loading_or_database(
    public_run: PublicRun,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    public_run.output.parent.mkdir()
    public_run.output.write_text("Original immutable result.\n")
    monkeypatch.setattr(
        runner,
        "load_bundle",
        lambda: pytest.fail("Existing output must fail before loading tasks"),
    )
    with pytest.raises(SystemExit) as result:
        runner.main()
    assert result.value.code == 2
    assert public_run.output.read_text() == "Original immutable result.\n"
    assert public_run.database_calls == 0


@pytest.mark.parametrize(
    "kind", ["outside", "symlink_file", "symlink_parent", "traversal"]
)
def test_unsafe_output_is_rejected_before_loading_or_database(
    public_run: PublicRun,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    outside = public_run.root.parent / "outside"
    outside.mkdir()
    protected = outside / "result.json"
    protected.write_text("Unrelated content.\n")
    public_run.output.parent.mkdir()
    if kind == "outside":
        output = protected
    elif kind == "symlink_file":
        public_run.output.symlink_to(protected)
        output = public_run.output
    elif kind == "symlink_parent":
        link = public_run.root / "qa" / "linked"
        link.symlink_to(outside, target_is_directory=True)
        output = link / "another.json"
    else:
        output = public_run.root / "qa" / ".." / ".." / "outside" / "new.json"
    monkeypatch.setattr(sys, "argv", ["evaluation-lab", "--output", str(output)])
    monkeypatch.setattr(
        runner,
        "load_bundle",
        lambda: pytest.fail("Unsafe output must fail before loading tasks"),
    )
    with pytest.raises(ValueError):
        runner.main()
    assert protected.read_text() == "Unrelated content.\n"
    assert not (outside / "new.json").exists()
    assert not (outside / "another.json").exists()
    assert public_run.database_calls == 0


@pytest.mark.parametrize(
    "extra",
    [
        ["--split", "sealed"],
        ["--sealed"],
        ["--input", "sealed/questions.json"],
        ["--arm", "live_model"],
    ],
)
def test_unapproved_cli_route_fails_before_loading_or_database(
    public_run: PublicRun,
    monkeypatch: pytest.MonkeyPatch,
    extra: list[str],
) -> None:
    monkeypatch.setattr(
        sys, "argv", ["evaluation-lab", "--output", str(public_run.output), *extra]
    )
    monkeypatch.setattr(
        runner,
        "load_bundle",
        lambda: pytest.fail("Invalid CLI must fail before loading tasks"),
    )
    with pytest.raises(SystemExit) as result:
        runner.main()
    assert result.value.code == 2
    assert not public_run.output.exists()
    assert public_run.database_calls == 0


def test_audit_does_not_start_database_or_claim_custody(
    public_run: PublicRun,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys, "argv", ["evaluation-lab", "--audit"])
    runner.main()
    assert json.loads(capsys.readouterr().out) == {
        "scope": "unit-public-only",
        "calibration_plan": {"calibration_status": "not_run"},
    }
    assert public_run.database_calls == 0
    assert not public_run.output.exists()


def test_source_changes_after_freeze_make_completed_observations_incomplete(
    public_run: PublicRun,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = public_run.source_hashes()

    def mutate_source(
        tasks: list[Task], report: Record, checkpoint: Any, emit: Any
    ) -> None:
        report["observations"].extend(observation(t) for t in tasks)
        report["database_lifecycle"].append(
            {"group": "unit-double", "created": True, "removed": True}
        )
        checkpoint()
        public_run.source.write_text("# Changed while observations were produced\n")

    monkeypatch.setattr(runner, "execute", mutate_source)
    with pytest.raises(SystemExit) as result:
        runner.main()
    assert result.value.code == 1
    report = read_report(public_run)
    assert report["freeze"]["source_sha256"] == original
    assert report["source_matches_freeze"] is False
    assert report["status"] == "incomplete"
    assert report["score"]["denominator"] == len(report["observations"]) == 3


@pytest.mark.parametrize("removed", [False, None])
def test_unconfirmed_cleanup_cannot_be_a_completed_run(
    public_run: PublicRun,
    monkeypatch: pytest.MonkeyPatch,
    removed: bool | None,
) -> None:
    def complete_but_unclean(
        tasks: list[Task], report: Record, checkpoint: Any, emit: Any
    ) -> None:
        report["observations"].extend(observation(t) for t in tasks)
        report["database_lifecycle"].append(
            {"group": "unit-double", "created": True, "removed": removed}
        )
        checkpoint()

    monkeypatch.setattr(runner, "execute", complete_but_unclean)
    with pytest.raises(SystemExit) as result:
        runner.main()
    assert result.value.code == 1
    report = read_report(public_run)
    assert report["status"] == "incomplete"
    assert report["database_lifecycle"][0]["removed"] is removed
    assert report["score"]["deterministic_passed"] == 3


def test_oversize_checkpoint_does_not_destroy_last_saved_observations(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "checkpoint.json"
    with destination.open("w+") as handle:
        runner.save(handle, {"observations": [{"task_id": "N18-DEV-001"}]})
        previous = destination.read_bytes()
        with pytest.raises(ValueError, match="output budget"):
            runner.save(handle, {"excessive": "x" * 2_000_001})
        assert destination.read_bytes() == previous


@dataclass
class FakeEngine:
    disposed: bool = False

    @contextmanager
    def begin(self) -> Iterator[object]:
        yield object()

    def dispose(self) -> None:
        self.disposed = True


@pytest.fixture
def execute_environment(monkeypatch: pytest.MonkeyPatch) -> tuple[Record, list[str]]:
    report: Record = {
        "observations": [],
        "database_lifecycle": [],
        "group_errors": [],
        "interrupted": False,
    }
    calls: list[str] = []

    @contextmanager
    def owned(
        label: str,
        lifecycle: list[Record],
        remaining_seconds: float = runner.TOTAL_SECONDS,
    ) -> Iterator[FakeEngine]:
        entry = {"group": label, "created": True, "removed": None}
        lifecycle.append(entry)
        try:
            yield FakeEngine()
        finally:
            entry["removed"] = True

    @contextmanager
    def reader(engine: FakeEngine) -> Iterator[object]:
        yield object()

    def ordinary(engine: Any, tokens: Any, selected: Task) -> Record:
        calls.append(selected.id)
        return {"value": 2}

    def recover(engine: Any, emit: Any, observations: Record) -> None:
        observations["admission"] = {"status": "passed", "value": 2}

    monkeypatch.setattr(runner, "owned_database", owned)
    monkeypatch.setattr(runner, "ingest", lambda *_: None)
    monkeypatch.setattr(runner, "seed", lambda *_: {})
    monkeypatch.setattr(runner, "local_reader", reader)
    monkeypatch.setattr(runner, "answer_task", ordinary)
    monkeypatch.setattr(runner, "retrieval_task", ordinary)
    monkeypatch.setattr(runner, "ticket_task", ordinary)
    monkeypatch.setattr(
        runner,
        "metrics_task",
        lambda engine, read, tokens, selected: ordinary(engine, tokens, selected),
    )
    monkeypatch.setattr(runner, "recovery_exercise", recover)
    monkeypatch.setattr(runner, "commit_exercise", lambda *_args, **_kwargs: None)
    return report, calls


def group_tasks() -> list[Task]:
    return [
        task(1),
        task(2),
        task(3, "policy_evidence", "retrieval_group"),
        task(4, "tickets", "commit_boundary_recovery"),
        task(5, "metrics", "manual_one_of_four"),
        task(6, "recovery", "recovery_admission"),
    ]


def test_failed_fixture_restoration_stops_remaining_same_database_tasks(
    execute_environment: tuple[Record, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report, calls = execute_environment

    def failed_restore(engine: Any, tokens: Any, selected: Task) -> Record:
        calls.append(selected.id)
        raise ScenarioRestoreFailed()

    monkeypatch.setattr(runner, "answer_task", failed_restore)
    checkpoints: list[int] = []
    runner.execute(
        group_tasks(),
        report,
        lambda: checkpoints.append(len(report["observations"])),
        lambda _: None,
    )
    assert "N18-DEV-001" in calls
    assert "N18-DEV-002" not in calls
    assert "N18-DEV-003" in calls
    first = report["observations"][0]
    assert first["status"] == "error"
    assert first["facts"] == {"error_class": "ScenarioRestoreFailed"}
    assert {"group": "order_facts", "error_class": "ScenarioRestoreFailed"} in report[
        "group_errors"
    ]
    assert all(row["removed"] is True for row in report["database_lifecycle"])
    assert checkpoints and checkpoints[0] == 1


def test_total_budget_prevents_the_next_task_from_starting(
    execute_environment: tuple[Record, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report, calls = execute_environment
    elapsed = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: elapsed[0])

    def consume_budget(engine: Any, tokens: Any, selected: Task) -> Record:
        calls.append(selected.id)
        elapsed[0] = float(runner.TOTAL_SECONDS + 1)
        return {"value": 2}

    monkeypatch.setattr(runner, "answer_task", consume_budget)
    runner.execute(group_tasks(), report, lambda: None, lambda _: None)
    assert calls == ["N18-DEV-001"]
    assert report["interrupted"] is True
    assert len(report["observations"]) == 1
    assert all(row["removed"] is True for row in report["database_lifecycle"])


def test_setup_failure_cleans_owned_double_without_leaking_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    lifecycle: list[Record] = []
    container = "a" * 64

    class DockerDouble:
        def run(self, *args: str) -> str:
            events.append("cleanup_query")
            assert "id=" + container in args
            assert "--no-trunc" in args
            return ""

    @contextmanager
    def database() -> Iterator[SimpleNamespace]:
        events.append("created")
        try:
            yield SimpleNamespace(
                url="postgresql+psycopg://127.0.0.1/opspilot_n07_unit",
                container=container,
                docker=DockerDouble(),
            )
        finally:
            assert signal.getitimer(signal.ITIMER_REAL)[0] == 0
            events.append("removed")

    def fail_migration(url: str) -> None:
        raise RuntimeError(PRIVATE_DETAIL)

    monkeypatch.setattr(runner, "database", database)
    monkeypatch.setattr(runner, "migrate", fail_migration)
    with pytest.raises(RuntimeError), runner.owned_database("unit", lifecycle, 3):
        pytest.fail("Failed setup cannot yield an engine")
    assert events == ["created", "removed", "cleanup_query"]
    assert lifecycle == [{"group": "unit", "created": True, "removed": True}]


SQL_ASSETS = (
    "backend/migrations/sql/0001_business.sql",
    "backend/migrations/sql/0002_workflow.sql",
    "backend/migrations/sql/0002_effect_integrity.sql",
)


@pytest.fixture
def isolated_freeze_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Copy only permitted freeze inputs; never mutate the real project."""
    project = tmp_path / "freeze-project"
    for relative in sorted(set(runner.source_hashes()) | set(SQL_ASSETS)):
        target = project / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(
            (Path(__file__).resolve().parents[2] / relative).read_bytes()
        )
    monkeypatch.setattr(runner, "ROOT", project)
    monkeypatch.setattr(runner, "SOURCE", project / "data/processed/n05")
    return project


@pytest.mark.parametrize("relative", SQL_ASSETS)
def test_migration_sql_mutation_changes_source_freeze(
    isolated_freeze_tree: Path, relative: str
) -> None:
    before = runner.source_hashes()
    assert set(SQL_ASSETS) <= before.keys()
    asset = isolated_freeze_tree / relative
    asset.write_bytes(asset.read_bytes() + b"\n-- Owned regression mutation.\n")
    after = runner.source_hashes()
    assert after[relative] != before[relative]
    assert {key for key in before if before[key] != after[key]} == {relative}


@pytest.mark.parametrize("relative", SQL_ASSETS)
def test_missing_required_migration_sql_refuses_source_freeze(
    isolated_freeze_tree: Path, relative: str
) -> None:
    (isolated_freeze_tree / relative).unlink()
    with pytest.raises(ValueError, match="required public source"):
        runner.source_hashes()


@pytest.mark.parametrize("relative", SQL_ASSETS)
def test_symlink_migration_sql_refuses_source_freeze(
    isolated_freeze_tree: Path, relative: str
) -> None:
    asset = isolated_freeze_tree / relative
    owned_target = isolated_freeze_tree / "owned-sql-copy.txt"
    owned_target.write_bytes(asset.read_bytes())
    asset.unlink()
    asset.symlink_to(owned_target)
    with pytest.raises(ValueError, match="required public source"):
        runner.source_hashes()


def test_symlink_migration_sql_directory_refuses_source_freeze(
    isolated_freeze_tree: Path,
) -> None:
    directory = isolated_freeze_tree / "backend/migrations/sql"
    owned_target = isolated_freeze_tree / "owned-sql-directory"
    directory.rename(owned_target)
    directory.symlink_to(owned_target, target_is_directory=True)
    with pytest.raises(ValueError, match="required public source"):
        runner.source_hashes()


def test_additional_sql_asset_is_bound_without_changing_python(
    isolated_freeze_tree: Path,
) -> None:
    before = runner.source_hashes()
    relative = "backend/migrations/sql/owned-future-migration.sql"
    (isolated_freeze_tree / relative).write_text("-- Owned SQL test asset.\n")
    after = runner.source_hashes()
    assert set(after) - set(before) == {relative}
    assert all(after[key] == digest for key, digest in before.items())
