"""Failure accounting and independent answer-oracle checks without a database."""

import copy
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.answers import lab
from app.answers.contracts import (
    CONTRACT_VERSION,
    PROMPT_VERSION,
    RULESET_VERSION,
    AnswerResponse,
    Draft,
    Explanation,
    Finding,
    NextStep,
    OrderFacts,
    Viewer,
)


def gap_response(case: dict[str, Any]) -> AnswerResponse:
    """Hand-built unsupported-question oracle; never calls determine/render_plan."""
    order = OrderFacts.model_validate(case["order"])
    context = case["context"]
    reason = "This question is outside the supported delivery/status inquiry scope."
    next_step = NextStep(
        kind="manual_review", text="Request human investigation. No ticket was created."
    )
    return AnswerResponse(
        contract_version=CONTRACT_VERSION,
        identity=Viewer(
            user_id=context["actor_id"], org_id=context["org_id"], role="service"
        ),
        order=order,
        observed_at=datetime.fromisoformat(context["observed_at"]),
        finding=Finding(
            code="insufficient_evidence",
            reason=reason,
            ruleset_version=RULESET_VERSION,
            elapsed_seconds=None,
            threshold_seconds=None,
            citation_ids=[],
        ),
        evidence=[],
        template=Explanation(
            text=(
                f"{order.id} {order.status} {case['order']['promised_at']} "
                f"{context['observed_at']} {reason} {next_step.text}"
            ),
            citation_ids=[],
        ),
        model_draft=Draft(
            status="skipped",
            text=None,
            citation_ids=[],
            model_id=None,
            prompt_version=PROMPT_VERSION,
            attempts=0,
            elapsed_ms=0,
            cost_status="not_incurred",
        ),
        limitations=["Synthetic evidence only."],
        next_step=next_step,
        effects_performed=False,
    )


def three_cases() -> dict[str, Any]:
    fixture = lab.read_fixture()
    original = fixture["cases"][14]
    fixture["cases"] = [copy.deepcopy(original) for _ in range(3)]
    for number, case in enumerate(fixture["cases"]):
        case["id"] = f"accounting-case-{number}"
    return fixture


def test_frozen_fixture_has_declared_scenarios_and_explicit_unrun_model() -> None:
    fixture = lab.read_fixture()
    assert len(fixture["cases"]) == 16
    assert (
        sum(
            case["expected"]["finding"] == "insufficient_evidence"
            for case in fixture["cases"]
        )
        == 6
    )
    assert fixture["protocol"]["real_model_status"] == "not_run"
    assert fixture["protocol"]["human_rubric"]["judgments"] is None


def test_fixture_tampering_does_not_update_its_digest_implicitly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / lab.FIXTURE.name
    path.write_bytes(lab.FIXTURE.read_bytes() + b" ")
    path.with_suffix(".sha256").write_bytes(
        lab.FIXTURE.with_suffix(".sha256").read_bytes()
    )
    monkeypatch.setattr(lab, "FIXTURE", path)
    with pytest.raises(ValueError, match="digest"):
        lab.read_fixture()


def portable_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Copy only public source inputs; no owner reports or earlier freeze exists."""
    original_root = lab.FIXTURE.parents[2]
    for relative in lab._PROTOCOL_SOURCES:
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((original_root / relative).read_bytes())
    monkeypatch.setattr(lab, "ROOT", tmp_path)
    monkeypatch.setattr(lab, "FIXTURE", tmp_path / lab._FIXTURE_RELATIVE)
    monkeypatch.setattr(lab, "PROTOCOL", tmp_path / "owner-record-not-present.json")
    return tmp_path / "qa/answer-protocol.json"


def test_portable_prepare_needs_no_owner_record_database_or_model_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = portable_checkout(tmp_path, monkeypatch)

    def forbidden(*_: Any, **__: Any) -> Any:
        pytest.fail("Preparation must not execute the experiment or open a database")

    monkeypatch.setattr(lab, "database", forbidden)
    monkeypatch.setattr(lab, "migrate", forbidden)
    monkeypatch.setattr(lab, "run_rehearsal", forbidden)
    monkeypatch.setattr(
        sys, "argv", ["answer-lab", "--prepare-protocol", str(destination)]
    )
    lab.main()
    protocol = lab._read_protocol(destination)
    assert protocol["database_calls_during_preparation"] == 0
    assert protocol["model_calls_during_preparation"] == 0
    assert protocol["real_model"]["status"] == "not_run"
    assert not lab.PROTOCOL.exists() and not (tmp_path / "docs/evidence").exists()
    snapshots = destination.parent / protocol["source_snapshot_directory"]
    assert len(list(snapshots.rglob("*.snapshot"))) == len(lab._PROTOCOL_SOURCES)


def test_prospective_freeze_detects_changed_source_before_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = portable_checkout(tmp_path, monkeypatch)
    lab.prepare_protocol(destination)
    assert lab._read_protocol(destination)["frozen_before_first_execution"] is True
    (tmp_path / "backend/app/answers/rules.py").write_text("changed source")
    with pytest.raises(ValueError, match="source changed"):
        lab._read_protocol(destination)


def test_prepare_never_overwrites_an_existing_protocol_or_snapshots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = portable_checkout(tmp_path, monkeypatch)
    protocol = lab.prepare_protocol(destination)
    snapshots = destination.parent / protocol["source_snapshot_directory"]
    original = {
        path: path.read_bytes()
        for path in [destination, *snapshots.rglob("*.snapshot")]
    }
    with pytest.raises(FileExistsError):
        lab.prepare_protocol(destination)
    assert all(path.read_bytes() == value for path, value in original.items())


@pytest.mark.parametrize("fault", ["digest", "missing_source", "linked_source"])
def test_prepare_validates_inputs_before_creating_a_freeze(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    destination = portable_checkout(tmp_path, monkeypatch)
    source = tmp_path / "backend/app/answers/rules.py"
    if fault == "digest":
        lab.FIXTURE.write_bytes(lab.FIXTURE.read_bytes() + b" ")
    elif fault == "missing_source":
        source.unlink()
    else:
        target = tmp_path / "linked-rules.py"
        source.rename(target)
        source.symlink_to(target)
    with pytest.raises((OSError, ValueError)):
        lab.prepare_protocol(destination)
    assert not destination.exists()
    assert not destination.with_name(destination.name + ".sources").exists()


def test_missing_protocol_or_changed_snapshot_never_falls_back_to_a_new_freeze(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = portable_checkout(tmp_path, monkeypatch)
    with pytest.raises(FileNotFoundError):
        lab._read_protocol(destination)
    protocol = lab.prepare_protocol(destination)
    snapshot = (
        destination.parent
        / protocol["source_snapshot_directory"]
        / "backend/app/answers/rules.py.snapshot"
    )
    snapshot.write_text("changed archived bytes")
    with pytest.raises(ValueError, match="snapshot changed"):
        lab._read_protocol(destination)


def test_incomplete_protocol_source_map_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = portable_checkout(tmp_path, monkeypatch)
    protocol = lab.prepare_protocol(destination)
    protocol["source_sha256"].pop("backend/app/answers/rules.py")
    destination.write_text(json.dumps(protocol))
    with pytest.raises(ValueError, match="complete public protocol"):
        lab._read_protocol(destination)


@pytest.mark.parametrize("fault", ["finding", "citation", "model"])
def test_independent_labels_reject_wrong_findings_citations_and_faked_model_results(
    fault: str,
) -> None:
    fixture = lab.read_fixture()
    case = fixture["cases"][14]
    response = gap_response(case)
    assert lab.assess_case(case, response, fixture["protocol"]) == []
    raw = response.model_dump()
    if fault == "finding":
        raw["finding"]["code"] = "follow_up_available"
        expected = "determination_mismatch"
    elif fault == "citation":
        raw["finding"]["citation_ids"] = ["policy:syn-policy-b-01:2:P01"]
        expected = "citation_mismatch"
    else:
        raw["model_draft"].update(
            status="generated",
            text="Fake live success",
            attempts=1,
            model_id="unapproved",
        )
        expected = "unrun_model_misrepresented"
    changed = AnswerResponse.model_validate(raw)
    assert expected in lab.assess_case(case, changed, fixture["protocol"])


def test_runtime_failure_stays_in_denominator_without_logging_exception_text() -> None:
    fixture = three_cases()
    calls = 0

    def execute(case: dict[str, Any]) -> AnswerResponse:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("sensitive diagnostic must not be copied")
        return gap_response(case)

    report = lab.evaluate(fixture, execute)
    assert report["declared_cases"] == report["attempted_cases"] == 3
    assert report["passed_cases"] == 2 and report["failed_cases"] == 1
    assert report["pass_fraction"] == pytest.approx(2 / 3)
    assert report["cases"][1]["error_class"] == "RuntimeError"
    assert "sensitive diagnostic" not in json.dumps(report)
    assert all(row["real_model"]["status"] == "not_run" for row in report["cases"])


@pytest.mark.parametrize("error", [KeyboardInterrupt, lab.ScenarioRestoreFailed])
def test_interruption_or_failed_restore_preserves_prior_output_and_declared_denominator(
    error: type[BaseException],
) -> None:
    fixture = three_cases()
    calls = 0

    def execute(case: dict[str, Any]) -> AnswerResponse:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise error()
        return gap_response(case)

    report = lab.evaluate(fixture, execute)
    assert calls == 2
    assert report["declared_cases"] == 3 and report["attempted_cases"] == 2
    assert report["unattempted_cases"] == 1 and report["pass_fraction"] is None
    assert report["cases"][0]["first_output"] is not None
    assert report["cases"][1]["status"] == "failed"
    assert report["cases"][2]["attempts"] == 0
    assert report["score_status"] == "incomplete"


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_setup_failure_never_claims_success_or_unconfirmed_cleanup(
    monkeypatch: pytest.MonkeyPatch, cleanup_fails: bool
) -> None:
    cleaned = []

    @contextmanager
    def temporary() -> Iterator[SimpleNamespace]:
        try:
            yield SimpleNamespace(url="unused-test-endpoint")
        finally:
            cleaned.append(True)
            if cleanup_fails:
                raise RuntimeError("cleanup diagnostic")

    def fail_migration(_: str) -> None:
        raise ValueError("private connection diagnostic")

    monkeypatch.setattr(lab, "database", temporary)
    monkeypatch.setattr(lab, "migrate", fail_migration)
    monkeypatch.setattr(lab, "_read_protocol", lambda: {})
    report = lab.run_rehearsal()
    assert cleaned == [True] and report["execution_status"] == "failed"
    assert report["template"]["declared_cases"] == 16
    assert report["template"]["attempted_cases"] == 0
    assert report["template"]["unattempted_cases"] == 16
    assert report["disposable_database_removed"] is (not cleanup_fails)
    assert "diagnostic" not in json.dumps(report)
    if cleanup_fails:
        assert report["cleanup_status"] == "not_confirmed_after_error"


def test_cli_refuses_to_overwrite_an_existing_first_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "first.json"
    output.write_text("preserved first output")
    monkeypatch.setattr(sys, "argv", ["answer-lab", "--output", str(output)])

    def forbidden_run() -> dict[str, Any]:
        pytest.fail("Existing evidence must be rejected before any experiment")

    monkeypatch.setattr(lab, "run_rehearsal", forbidden_run)
    with pytest.raises(SystemExit) as caught:
        lab.main()
    assert caught.value.code == 1 and output.read_text() == "preserved first output"
