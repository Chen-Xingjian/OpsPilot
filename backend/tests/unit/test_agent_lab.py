"""Report-layer fault tests with doubles; these do not prove real PG recovery."""

import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.agent import lab as agent_lab
from app.analytics import lab as analytics_lab
from app.tickets import lab as ticket_lab

lab: ModuleType = agent_lab


@pytest.fixture(params=[agent_lab, ticket_lab, analytics_lab], autouse=True)
def selected_report_module(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All real lab CLIs must preserve failures and scoped cleanup evidence."""
    monkeypatch.setitem(globals(), "lab", request.param)


SCENARIOS = (
    "admission",
    "process_death",
    "recovery",
    "scope",
    "cancellation",
    "revocation",
)
PRIVATE_DETAIL = "sentinel-private-diagnostic"


@dataclass
class DockerObservation:
    """Model container-ID filtering separately from container-name filtering."""

    container_id: str = "a" * 64
    container_name: str = "opspilot-n07-report-test"
    exists: bool = False
    unavailable: bool = False
    calls: list[tuple[str, ...]] = field(default_factory=list)

    def run(self, *args: str) -> str:
        self.calls.append(args)
        if self.unavailable:
            raise RuntimeError(PRIVATE_DETAIL)
        assert args[:3] == ("container", "ls", "--all")
        assert "--filter" in args
        selected = args[args.index("--filter") + 1]
        if selected.startswith("id="):
            matches = self.container_id.startswith(selected[3:])
        elif selected.startswith("name="):
            matches = selected[5:] in {
                self.container_name,
                "^/" + self.container_name + "$",
            }
        else:
            raise AssertionError("An owned ID or name must scope the query")
        if not self.exists or not matches:
            return ""
        return self.container_id if "--no-trunc" in args else self.container_id[:12]


@dataclass
class ReportEnvironment:
    docker: DockerObservation = field(default_factory=DockerObservation)
    database_entered: bool = False
    database_exited: bool = False
    disposed: bool = False
    creation_error: bool = False
    engine_created: bool = False

    @contextmanager
    def begin(self) -> Iterator[object]:
        yield object()

    def dispose(self) -> None:
        self.disposed = True

    @contextmanager
    def database(self) -> Iterator[SimpleNamespace]:
        self.database_entered = True
        if self.creation_error:
            raise RuntimeError(PRIVATE_DETAIL)
        try:
            yield SimpleNamespace(
                container=self.docker.container_id,
                url="postgresql+psycopg://127.0.0.1/opspilot_n07_report_test",
                docker=self.docker,
            )
        finally:
            self.database_exited = True

    def create_engine(self, url: str) -> "ReportEnvironment":
        self.engine_created = True
        return self


def setup_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, ReportEnvironment]:
    output = tmp_path / "result.json"
    environment = ReportEnvironment()
    monkeypatch.setattr(sys, "argv", ["agent-lab", "--output", str(output)])
    monkeypatch.setattr(lab, "ROOT", tmp_path)
    if lab is analytics_lab:
        migration = tmp_path / "backend/migrations/versions/0009_operational_metrics.py"
        migration.parent.mkdir(parents=True)
        migration.write_text("# Report-test source only\n")
    monkeypatch.setattr(lab, "database", environment.database)
    monkeypatch.setattr(lab, "migrate", lambda _: None)
    monkeypatch.setattr(lab, "create_engine", environment.create_engine)
    monkeypatch.setattr(lab, "import_fixtures", lambda *_: {"test_fixture": 1})
    monkeypatch.setattr(lab, "current", lambda _: "test-schema-only")
    return output, environment


def successful_exercise(
    engine: object, emit: object, observations: dict[str, Any] | None = None
) -> dict[str, Any]:
    selected = observations if observations is not None else {}
    selected.update({name: {"status": "passed"} for name in SCENARIOS})
    return {"status": "passed", "scenarios": selected, "scope": "Report-layer test"}


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
def test_partial_failure_keeps_prior_current_and_unattempted_scenarios(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: type[BaseException],
) -> None:
    output, environment = setup_report(tmp_path, monkeypatch)

    def interrupted_exercise(
        engine: object, emit: object, observations: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        # Returning is deliberately impossible. Only the shared progress record
        # can preserve these observations through main's exception path.
        selected = observations if observations is not None else {}
        selected.update({name: {"status": "not_run"} for name in SCENARIOS})
        selected["admission"] = {"status": "passed", "http_status": 202}
        selected["process_death"] = {"status": "passed", "exit_code": -9}
        selected["recovery"] = {"status": "in_progress", "observed_epoch": 2}
        raise failure(PRIVATE_DETAIL)

    monkeypatch.setattr(lab, "exercise", interrupted_exercise)
    with pytest.raises(SystemExit) as result:
        lab.main()
    assert result.value.code == 1
    report = json.loads(output.read_text())
    assert report["status"] == "failed"
    assert report["failure_type"] == failure.__name__
    assert report["scenarios"]["admission"] == {"status": "passed", "http_status": 202}
    assert report["scenarios"]["process_death"] == {"status": "passed", "exit_code": -9}
    assert report["scenarios"]["recovery"] == {
        "status": "failed",
        "observed_epoch": 2,
        "failure_type": failure.__name__,
    }
    assert all(
        report["scenarios"][name]["status"] == "not_run" for name in SCENARIOS[3:]
    )
    assert report["owned_database_removed"] is True
    assert report["started_at"] and report["finished_at"]
    assert environment.database_exited and environment.disposed
    assert PRIVATE_DETAIL not in output.read_text()
    captured = capsys.readouterr()
    assert PRIVATE_DETAIL not in captured.out + captured.err


def test_failed_cleanup_observation_stays_unknown_and_prevents_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output, environment = setup_report(tmp_path, monkeypatch)
    environment.docker.unavailable = True
    monkeypatch.setattr(lab, "exercise", successful_exercise)
    with pytest.raises(SystemExit) as result:
        lab.main()
    assert result.value.code == 1
    report = json.loads(output.read_text())
    assert report["status"] == "failed"
    assert report["owned_database_removed"] is None
    assert report["cleanup_error_type"] == "RuntimeError"
    assert all(item["status"] == "passed" for item in report["scenarios"].values())
    assert PRIVATE_DETAIL not in output.read_text()
    assert environment.database_exited and environment.disposed


def test_existing_owned_container_is_not_mistaken_for_a_removed_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output, environment = setup_report(tmp_path, monkeypatch)
    environment.docker.exists = True
    monkeypatch.setattr(lab, "exercise", successful_exercise)
    with pytest.raises(SystemExit) as result:
        lab.main()
    assert result.value.code == 1
    report = json.loads(output.read_text())
    assert report["owned_database_removed"] is False
    assert report["status"] == "failed"
    assert len(environment.docker.calls) == 1
    assert environment.database_exited and environment.disposed


def test_setup_failure_keeps_cleanup_unknown_without_claiming_an_owned_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output, environment = setup_report(tmp_path, monkeypatch)
    environment.creation_error = True
    monkeypatch.setattr(lab, "exercise", successful_exercise)
    with pytest.raises(SystemExit) as result:
        lab.main()
    assert result.value.code == 1
    report = json.loads(output.read_text())
    assert report["status"] == "failed"
    assert report["failure_type"] == "RuntimeError"
    assert report["owned_database_removed"] is None
    assert report["scenarios"] == {}
    assert not environment.engine_created
    assert environment.docker.calls == []
    assert PRIVATE_DETAIL not in output.read_text()


def test_existing_output_is_preserved_before_database_or_scenario_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "first-result.json"
    original = b'{"status":"failed","original":true}\n'
    output.write_bytes(original)
    monkeypatch.setattr(sys, "argv", ["agent-lab", "--output", str(output)])
    calls: list[str] = []

    def forbidden(*args: Any, **kwargs: Any) -> None:
        calls.append("called")
        raise AssertionError("Existing evidence must prevent work")

    for name in ["database", "migrate", "create_engine", "exercise"]:
        monkeypatch.setattr(lab, name, forbidden)
    with pytest.raises(SystemExit) as result:
        lab.main()
    assert result.value.code == 2
    assert output.read_bytes() == original
    assert calls == []
