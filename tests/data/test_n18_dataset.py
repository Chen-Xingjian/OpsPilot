"""Adversarial public-dataset lineage/count checks; no sealed content is used."""

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from evals import dataset
from evals.contracts import Task, parse_task


@pytest.fixture
def public() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    manifest, tasks, _ = dataset.load_bundle()
    return copy.deepcopy(manifest), [task.model_dump() for task in tasks]


def test_actual_preparation_is_not_the_full_reserved_allocation() -> None:
    manifest, tasks, audit = dataset.load_bundle()
    assert len(tasks) == 60
    assert manifest["planned_counts"] == {
        "development": 60,
        "validation": 30,
        "sealed": 60,
    }
    assert audit["actual_origin_groups"] == 1
    assert audit["validation_available_count"] == 0
    assert audit["sealed_held_count"] is None
    assert audit["complete_150_ready"] is False
    assert audit["full_150_split_audit"] != "passed"
    assert manifest["public_files"]["validation"] is None


@pytest.mark.parametrize("split", ["validation", "sealed", "../sealed", "Development"])
def test_unprepared_or_unknown_split_cannot_be_loaded(split: str) -> None:
    with pytest.raises(dataset.DatasetUnavailable):
        dataset.load_public(split)


@pytest.mark.parametrize("change", ["missing", "duplicate", "wrong_category"])
def test_task_removal_duplication_or_category_laundering_fails(
    public: tuple[dict[str, Any], list[dict[str, Any]]], change: str
) -> None:
    manifest, tasks = public
    if change == "missing":
        tasks.pop()
    elif change == "duplicate":
        tasks[-1] = tasks[0]
    else:
        tasks[0]["category"] = "metrics"
    with pytest.raises(ValueError):
        dataset.audit_public(manifest, tasks)


@pytest.mark.parametrize(
    "change",
    [
        "available_validation",
        "held_count",
        "fake_custody",
        "questions",
        "extra",
        "false_count",
    ],
)
def test_reservations_or_unknown_content_cannot_masquerade_as_prepared(
    public: tuple[dict[str, Any], list[dict[str, Any]]], change: str
) -> None:
    manifest, tasks = public
    if change == "available_validation":
        manifest["available_public_counts"]["validation"] = 30
    elif change == "held_count":
        manifest["sealed"]["held_task_count"] = 60
    elif change == "fake_custody":
        manifest["sealed"]["access_denial_evidence"] = "another-folder"
    elif change == "questions":
        # A harmless sentinel tests rejection of an undeclared container; no
        # actual held-out item, answer or external file is read.
        manifest["sealed"]["questions"] = ["synthetic-contract-sentinel"]
    elif change == "extra":
        manifest["unknown_extra_payload"] = []
    else:
        manifest["validation"]["available_tasks"] = False
    with pytest.raises(dataset.DatasetUnavailable):
        dataset.audit_public(manifest, tasks)


def test_legacy_answer_aliases_cannot_be_rebranded_as_independent(
    public: tuple[dict[str, Any], list[dict[str, Any]]],
) -> None:
    manifest, tasks = public
    manifest["aliases"]["n05-syn-policy-b-01"] = "renamed-origin"
    with pytest.raises(dataset.DatasetUnavailable):
        dataset.audit_public(manifest, tasks)


def test_source_path_in_manifest_is_never_an_arbitrary_file_request(
    public: tuple[dict[str, Any], list[dict[str, Any]]],
) -> None:
    manifest, tasks = public
    manifest["sources"]["n05-orders"]["path"] = "../../private-data"
    with pytest.raises(dataset.DatasetUnavailable):
        dataset.audit_public(manifest, tasks)


def test_duplicate_json_properties_and_nonfinite_numbers_fail() -> None:
    for raw in (b'{"value":1,"value":2}', b'{"value":NaN}'):
        with pytest.raises(ValueError):
            dataset._json(raw)


def test_file_and_parent_symlinks_are_rejected(tmp_path: Path) -> None:
    content = tmp_path / "actual.json"
    content.write_text("{}")
    (tmp_path / "link.json").symlink_to(content)
    with pytest.raises(dataset.DatasetUnavailable):
        dataset._read(tmp_path, "link.json")
    actual = tmp_path / "actual"
    actual.mkdir()
    (actual / "tasks.json").write_text("{}")
    (tmp_path / "evals").symlink_to(actual, target_is_directory=True)
    with pytest.raises(dataset.DatasetUnavailable):
        dataset._read(tmp_path, "evals/tasks.json")


def test_exact_public_task_bytes_are_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    read = dataset._read

    def changed(root: Path, relative: str) -> bytes:
        raw = read(root, relative)
        return raw + b" " if relative == "evals/dev/tasks.json" else raw

    monkeypatch.setattr(dataset, "_read", changed)
    with pytest.raises(dataset.DatasetUnavailable, match="bytes"):
        dataset.load_bundle()


def test_source_byte_change_cannot_reuse_a_manifest_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read = dataset._read

    def changed(root: Path, relative: str) -> bytes:
        raw = read(root, relative)
        return raw + b" " if relative == "data/processed/n05/orders.jsonl" else raw

    monkeypatch.setattr(dataset, "_read", changed)
    with pytest.raises(dataset.DatasetUnavailable, match="source bytes"):
        dataset.load_bundle()


def two_origins() -> tuple[dict[str, Any], list[Task]]:
    tasks = []
    sources: dict[str, Any] = {}
    for split, group, short in [
        ("development", "first-origin", "DEV"),
        ("validation", "second-origin", "VAL"),
    ]:
        source = group + "-source"
        sources[source] = {
            "origin_group": group,
            "split": split,
            "sha256": hashlib.sha256(group.encode()).hexdigest(),
        }
        tasks.append(
            parse_task(
                {
                    "id": f"N18-{short}-001",
                    "split": split,
                    "category": "order_facts",
                    "origin_group": group,
                    "scenario_id": "test_only_lineage",
                    "provenance": {
                        "source_ids": [source],
                        "entity_ids": [group + "-order"],
                        "template_ids": [group + "-template"],
                        "derived_from": [],
                    },
                    "inputs": {},
                    "checks": [
                        {
                            "id": "status",
                            "path": "status",
                            "operator": "eq",
                            "expected": 200,
                        }
                    ],
                    "required_human_dimensions": [],
                }
            )
        )
    manifest = {
        "aliases": {},
        "origins": {
            "first-origin": {"split": "development"},
            "second-origin": {"split": "validation"},
        },
        "sources": sources,
        "derivation_origins": {},
    }
    return manifest, tasks


def test_independent_synthetic_lineage_contract_can_pass_without_claiming_custody() -> (
    None
):
    manifest, tasks = two_origins()
    audit = dataset.audit_origin_groups(tasks, manifest)
    assert audit["actual_origin_groups"] == 2
    assert audit["unseen_claim"] is False
    assert audit["full_150_split_audit"] != "passed"


@pytest.mark.parametrize(
    "kind",
    ["entity", "template", "source_bytes", "parent", "source_origin", "alias_cycle"],
)
def test_cross_split_exposure_is_rejected_despite_different_group_names(
    kind: str,
) -> None:
    manifest, tasks = two_origins()
    second = tasks[1].model_dump()
    if kind == "entity":
        second["provenance"]["entity_ids"] = tasks[0].provenance.entity_ids
    elif kind == "template":
        second["provenance"]["template_ids"] = tasks[0].provenance.template_ids
    elif kind == "source_bytes":
        manifest["sources"]["second-origin-source"]["sha256"] = manifest["sources"][
            "first-origin-source"
        ]["sha256"]
    elif kind == "parent":
        second["provenance"]["derived_from"] = [tasks[0].id]
    elif kind == "source_origin":
        manifest["sources"]["second-origin-source"]["origin_group"] = "first-origin"
    else:
        manifest["aliases"] = {"cycle-a": "cycle-b", "cycle-b": "cycle-a"}
    tasks[1] = parse_task(second)
    with pytest.raises(dataset.DatasetUnavailable):
        dataset.audit_origin_groups(tasks, manifest)


def test_unknown_parent_is_not_assumed_independent() -> None:
    manifest, tasks = two_origins()
    changed = tasks[1].model_dump()
    changed["provenance"]["derived_from"] = ["unknown-parent"]
    tasks[1] = parse_task(changed)
    with pytest.raises(dataset.DatasetUnavailable):
        dataset.audit_origin_groups(tasks, manifest)


def test_complete_gate_fails_without_generating_or_loading_missing_items(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import sys

    monkeypatch.setattr(sys, "argv", ["dataset", "--require-complete"])
    with pytest.raises(SystemExit) as error:
        dataset.main()
    assert error.value.code == 2
    actual = json.loads(capsys.readouterr().out)
    assert actual["complete_150_ready"] is False
    assert actual["sealed_held_count"] is None


@pytest.mark.parametrize("change", ["drop_paraphrase", "swap_answer", "legacy_count"])
def test_prior_development_cases_cannot_be_selected_after_results(
    public: tuple[dict[str, Any], list[dict[str, Any]]], change: str
) -> None:
    manifest, tasks = public
    if change == "drop_paraphrase":
        tasks[18]["inputs"]["case_ids"].pop()
    elif change == "swap_answer":
        tasks[0]["inputs"]["case_id"] = "N14-DEV-02"
    else:
        manifest["legacy_mapping"]["derived_case_count"] = 0
    with pytest.raises(dataset.DatasetUnavailable):
        dataset.audit_public(manifest, tasks)


def test_calibration_worksheet_is_pinned_unlabelled_and_reuses_tasks() -> None:
    plan, audit = dataset.load_calibration_plan()
    assert len(plan["selections"]) == 12
    assert audit["selected_existing_tasks"] == 12
    assert audit["adds_evaluation_tasks"] == 0
    assert audit["actual_human_labels"] == 0
    assert audit["calibration_status"] == "not_run"
    assert audit["agreement"] is None
    assert audit["suggestions_enabled"] is False


@pytest.mark.parametrize(
    "change",
    [
        "unknown_task",
        "duplicate",
        "task_hash",
        "dataset_hash",
        "human_label",
        "judge_suggestion",
        "response",
        "missing_rubric",
        "missing_kind",
        "extra",
    ],
)
def test_calibration_plan_cannot_fabricate_calibration_or_unpin_sources(
    change: str,
) -> None:
    manifest, tasks, _ = dataset.load_bundle()
    plan, _ = dataset.load_calibration_plan()
    row = plan["selections"][0]
    if change == "unknown_task":
        row["task_id"] = "N18-VAL-001"
    elif change == "duplicate":
        plan["selections"][1] = row
    elif change == "task_hash":
        row["task_sha256"] = "sha256:" + "0" * 64
    elif change == "dataset_hash":
        plan["development_dataset_sha256"] = "sha256:" + "0" * 64
    elif change == "human_label":
        row["human_label"] = {"supported_facts": 1}
    elif change == "judge_suggestion":
        row["judge_suggestion"] = 1
    elif change == "response":
        row["variant_response"] = "A response that was never observed."
    elif change == "missing_rubric":
        row["required_human_dimensions"].pop()
    elif change == "missing_kind":
        for entry in plan["selections"]:
            entry["teaching_purpose"] = "positive"
    else:
        row["actual_success"] = True
    with pytest.raises(dataset.DatasetUnavailable):
        dataset.audit_calibration_plan(
            plan, tasks, manifest["public_files"]["development"]["sha256"]
        )
