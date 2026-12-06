"""Exercise independent fixture oracles and fail-closed malformed inputs."""

from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import data.validate as validator
import pytest
from data.generate import build_dataset

type Record = dict[str, Any]

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests/fixtures/n05"
CASES: list[Record] = json.loads((FIXTURES / "invalid-cases.json").read_text())


@pytest.fixture(scope="session")
def corpus() -> dict[str, bytes]:
    return build_dataset(20261005)


@pytest.fixture
def directory(tmp_path: Path, corpus: dict[str, bytes]) -> Path:
    output = tmp_path / "corpus"
    output.mkdir()
    for name, content in corpus.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return output


def read_rows(directory: Path, name: str) -> list[Record]:
    return [json.loads(line) for line in (directory / name).read_text().splitlines()]


def write_manifest(directory: Path, manifest: Record) -> None:
    (directory / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def checksum(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def refresh_hash(directory: Path, name: str) -> None:
    manifest = json.loads((directory / "manifest.json").read_text())
    manifest["hashes"][name] = checksum(directory / name)
    write_manifest(directory, manifest)


def write_rows(directory: Path, name: str, rows: list[Record]) -> None:
    (directory / name).write_text(
        "".join(
            json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )
    refresh_hash(directory, name)


def test_complete_corpus_passes_independent_validation(directory: Path) -> None:
    report = validator.validate_directory(directory)
    assert report["accepted"] == {
        "organizations.jsonl": 2,
        "actors.jsonl": 40,
        "customers.jsonl": 200,
        "orders.jsonl": 5000,
        "tickets.jsonl": 1000,
        "metrics.jsonl": 120,
        "policies.jsonl": 28,
    }
    assert report["rejected"] == 0
    assert report["logical_sops"] == 24
    json.dumps(report)


def test_seed_rebuild_is_byte_identical_and_changed_seed_changes_business_data(
    corpus: dict[str, bytes], tmp_path: Path
) -> None:
    assert build_dataset(20261005) == corpus
    changed = build_dataset(20261006)
    assert changed["orders.jsonl"] != corpus["orders.jsonl"]
    assert changed["tickets.jsonl"] != corpus["tickets.jsonl"]
    for name, content in changed.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    assert validator.validate_directory(tmp_path)["seed"] == 20261006


def test_hand_counted_metric_and_empty_denominator() -> None:
    fixture = json.loads((FIXTURES / "metric-hand-oracle.json").read_text())
    result = validator.metric_oracle(fixture["orders"])
    assert result[("2026-09-02", "syn-org-a", "SG", "SGD")] == (4, 1, "0.250000")
    assert result[("2026-09-29", "syn-org-b", "SG", "SGD")] == (0, 0, None)
    assert result[("2026-09-03", "syn-org-a", "SG", "SGD")] == (1, 1, "1.000000")
    assert len(result) == 120


def test_metric_rounding_uses_six_places_half_up() -> None:
    fixture = json.loads((FIXTURES / "metric-hand-oracle.json").read_text())
    on_time = fixture["orders"][0]
    late = fixture["orders"][3]
    # 1/128 is a true halfway case: HALF_EVEN would incorrectly yield 0.007812.
    result = validator.metric_oracle(
        [copy.deepcopy(on_time) for _ in range(127)] + [late]
    )
    assert result[("2026-09-02", "syn-org-a", "SG", "SGD")] == (128, 1, "0.007813")


@pytest.mark.parametrize("case", CASES, ids=[str(case["case_id"]) for case in CASES])
def test_invalid_records_fail_after_hash_is_refreshed(
    directory: Path, case: Record
) -> None:
    name = str(case["file"])
    rows = read_rows(directory, name)
    operation = case["operation"]
    if operation == "remove":
        del rows[0][case["field"]]
    elif operation == "set":
        rows[0][case["field"]] = case["value"]
    elif operation == "increment":
        rows[0][case["field"]] += 1
    elif operation == "duplicate_first":
        rows[-1] = copy.deepcopy(rows[0])
    else:
        other = "b" if rows[0]["org_id"] == "syn-org-a" else "a"
        if operation == "foreign_customer":
            rows[0]["customer_id"] = f"syn-customer-{other}-001"
        elif operation == "foreign_owner":
            rows[0]["owner_actor_id"] = f"syn-actor-{other}-01"
        else:
            raise AssertionError("Unknown invalid fixture operation")
    write_rows(directory, name, rows)
    with pytest.raises(ValueError, match="^" + str(case["expected_code"]) + ":"):
        validator.validate_directory(directory)


@pytest.mark.parametrize("case", ["duplicate_key", "nan", "infinity", "malformed"])
def test_invalid_json_is_rejected_even_with_correct_hash(
    directory: Path, case: str
) -> None:
    path = directory / "orders.jsonl"
    lines = path.read_text().splitlines()
    if case == "duplicate_key":
        lines[0] = lines[0].replace(
            '"synthetic":true', '"synthetic":true,"synthetic":true'
        )
    elif case in {"nan", "infinity"}:
        row = json.loads(lines[0])
        row["amount"] = float("nan" if case == "nan" else "inf")
        lines[0] = json.dumps(row, sort_keys=True, separators=(",", ":"))
    else:
        lines[0] = "{"
    path.write_text("\n".join(lines) + "\n")
    refresh_hash(directory, "orders.jsonl")
    with pytest.raises(ValueError, match="^E_JSON:"):
        validator.validate_directory(directory)


def test_dropped_record_cannot_be_silently_accepted(directory: Path) -> None:
    write_rows(directory, "orders.jsonl", read_rows(directory, "orders.jsonl")[:-1])
    with pytest.raises(ValueError, match="^E_COUNT:"):
        validator.validate_directory(directory)


@pytest.mark.parametrize("entity", ["orders", "tickets"])
def test_terminal_state_requires_its_timestamp(directory: Path, entity: str) -> None:
    name = entity + ".jsonl"
    rows = read_rows(directory, name)
    rows[0]["status"] = "delivered" if entity == "orders" else "resolved"
    rows[0]["delivered_at" if entity == "orders" else "resolved_at"] = None
    write_rows(directory, name, rows)
    with pytest.raises(ValueError, match="^E_STATUS:"):
        validator.validate_directory(directory)


def test_ticket_resolution_before_creation_is_rejected(directory: Path) -> None:
    rows = read_rows(directory, "tickets.jsonl")
    rows[0]["status"] = "resolved"
    rows[0]["resolved_at"] = "2026-08-31T23:59:59Z"
    write_rows(directory, "tickets.jsonl", rows)
    with pytest.raises(ValueError, match="^E_TIME:"):
        validator.validate_directory(directory)


def test_overlapping_versions_fail_even_when_catalog_and_hashes_match(
    directory: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root = tmp_path / "independent-source-copy"
    manifest = json.loads((directory / "manifest.json").read_text())
    for name in manifest["source_hashes"]:
        destination = source_root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((REPO / name).read_bytes())
    policies = read_rows(directory, "policies.jsonl")
    versions = sorted(
        (row for row in policies if row["document_id"] == "syn-policy-a-01"),
        key=lambda row: row["version"],
    )
    versions[0]["valid_to"] = None
    catalog_path = source_root / "data/policies/catalog.json"
    catalog = json.loads(catalog_path.read_text())
    for row in catalog:
        if row["document_id"] == "syn-policy-a-01" and row["version"] == 1:
            row["valid_to"] = None
    catalog_path.write_text(json.dumps(catalog, indent=2) + "\n")
    manifest["source_hashes"]["data/policies/catalog.json"] = checksum(catalog_path)
    write_manifest(directory, manifest)
    write_rows(directory, "policies.jsonl", policies)
    monkeypatch.setattr(validator, "ROOT", source_root)
    with pytest.raises(ValueError, match="^E_VERSION:"):
        validator.validate_directory(directory)


def test_file_tamper_is_not_hidden_by_unchanged_manifest(directory: Path) -> None:
    path = directory / "orders.jsonl"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="^E_HASH:"):
        validator.validate_directory(directory)


def test_generator_source_hash_is_verified(directory: Path) -> None:
    manifest = json.loads((directory / "manifest.json").read_text())
    manifest["source_hashes"]["data/generate.py"] = "sha256:" + "0" * 64
    write_manifest(directory, manifest)
    with pytest.raises(ValueError, match="^E_HASH:"):
        validator.validate_directory(directory)


def test_manifest_path_traversal_is_rejected(directory: Path) -> None:
    manifest = json.loads((directory / "manifest.json").read_text())
    outside = directory.parent / "outside.json"
    outside.write_text("{}")
    manifest["hashes"]["../outside.json"] = checksum(outside)
    write_manifest(directory, manifest)
    with pytest.raises(ValueError, match="^E_PATH:"):
        validator.validate_directory(directory)


def test_symlink_input_is_rejected(directory: Path) -> None:
    original = directory / "orders.jsonl"
    target = directory.parent / "outside.jsonl"
    target.write_bytes(original.read_bytes())
    original.unlink()
    original.symlink_to(target)
    with pytest.raises(ValueError, match="^E_PATH:"):
        validator.validate_directory(directory)


@pytest.mark.parametrize("kind", ["ancestor_symlink", "lexical_parent"])
def test_unsafe_input_directory_path_is_rejected(directory: Path, kind: str) -> None:
    if kind == "ancestor_symlink":
        alias = directory.parent / "alias"
        alias.symlink_to(directory.parent, target_is_directory=True)
        candidate = alias / directory.name
    else:
        candidate = directory / ".." / directory.name
    with pytest.raises(ValueError, match="^E_PATH:"):
        validator.validate_directory(candidate)


def test_unknown_file_is_not_silently_ignored(directory: Path) -> None:
    (directory / "unexpected.txt").write_text("unmanaged synthetic content")
    with pytest.raises(ValueError, match="^E_PATH:"):
        validator.validate_directory(directory)


def test_validator_cli_fails_without_record_disclosure(directory: Path) -> None:
    write_rows(directory, "orders.jsonl", read_rows(directory, "orders.jsonl")[:-1])
    result = subprocess.run(
        [sys.executable, "-m", "data.validate", str(directory)],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["status"] == "failed"
    assert report["error"].startswith("E_COUNT:")
    assert "syn-order-" not in result.stdout + result.stderr


def test_generator_check_and_idempotency_do_not_write_existing_output(
    directory: Path,
) -> None:
    before = {
        path.relative_to(directory).as_posix(): (
            path.read_bytes(),
            path.stat().st_mtime_ns,
        )
        for path in directory.rglob("*")
        if path.is_file()
    }
    for suffix in (["--check"], []):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "data.generate",
                "--output",
                str(directory),
                *suffix,
            ],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    after = {
        path.relative_to(directory).as_posix(): (
            path.read_bytes(),
            path.stat().st_mtime_ns,
        )
        for path in directory.rglob("*")
        if path.is_file()
    }
    assert after == before


def test_generator_refuses_unrelated_output_without_replacement(tmp_path: Path) -> None:
    directory = tmp_path / "unrelated"
    directory.mkdir()
    sentinel = directory / "important.txt"
    sentinel.write_text("Keep this unrelated synthetic test file.")
    before = sentinel.read_bytes()
    result = subprocess.run(
        [sys.executable, "-m", "data.generate", "--output", str(directory)],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert sentinel.read_bytes() == before
    assert list(directory.iterdir()) == [sentinel]
