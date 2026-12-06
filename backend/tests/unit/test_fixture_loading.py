"""Startup integrity and immutable snapshots are separate from HTTP authorization."""

import hashlib
import json
import shutil
from pathlib import Path
from typing import cast

import pytest
from data.validate import validate_directory
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.orders.fixtures as fixtures
from app.config import Settings
from app.main import create_app


@pytest.fixture
def copied_directory(tmp_path: Path) -> Path:
    directory = tmp_path / "dataset"
    shutil.copytree(fixtures.DEFAULT_DIRECTORY, directory)
    return directory


def corrupt_domain_and_refresh_hash(directory: Path) -> None:
    path = directory / "orders.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[0]["created_at"] = "2026-09-30T23:59:59Z"
    rows[0]["promised_at"] = "2026-09-01T00:00:00Z"
    path.write_text(
        "".join(
            json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"
            for row in rows
        )
    )
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["hashes"]["orders.jsonl"] = (
        "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    )
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


@pytest.mark.parametrize("kind", ["hash", "domain", "missing"])
def test_invalid_fixture_refuses_startup(copied_directory: Path, kind: str) -> None:
    path = copied_directory / "orders.jsonl"
    if kind == "hash":
        path.write_bytes(path.read_bytes() + b"\n")
    elif kind == "domain":
        corrupt_domain_and_refresh_hash(copied_directory)
    else:
        path.unlink()
    with pytest.raises(ValueError):
        create_app(Settings("development", True), fixture_directory=copied_directory)


def test_changed_manifest_after_validation_cannot_be_an_unvalidated_baseline(
    copied_directory: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_validate = validate_directory

    def validate_then_corrupt(directory: Path) -> object:
        result = original_validate(directory)
        corrupt_domain_and_refresh_hash(directory)
        return result

    monkeypatch.setattr(fixtures, "validate_directory", validate_then_corrupt)
    with pytest.raises(ValueError, match="changed"):
        fixtures.load_snapshot(copied_directory)


def test_snapshot_stays_immutable_after_file_changes(copied_directory: Path) -> None:
    snapshot = fixtures.load_snapshot(copied_directory)
    facts = snapshot.owned_order("syn-order-000035")
    assert facts is not None
    with pytest.raises(ValidationError):
        facts.amount = "0.00"
    with pytest.raises(TypeError):
        # The deliberate cast exercises runtime immutability despite static safety.
        cast(dict[str, object], snapshot.orders)["syn-order-000035"] = snapshot.orders[
            "syn-order-000035"
        ]
    application = create_app(
        Settings("development", True), fixture_directory=copied_directory
    )
    with TestClient(
        application, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 8001)
    ) as client:
        before = client.get("/api/orders/syn-order-000035").json()
        corrupt_domain_and_refresh_hash(copied_directory)
        after = client.get("/api/orders/syn-order-000035").json()
    before.pop("request_id")
    after.pop("request_id")
    assert after == before
