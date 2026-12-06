"""Exercise local proposal drift, privacy and false-approval boundaries."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from scripts import rc_manifest as rc
from scripts.release_gate import EvidenceError, canonical_hash


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path.resolve() / "source"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name in rc.ANCHORS:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("synthetic public fixture\n")
    (root / ".gitignore").write_text(".env\nsealed/\nqa/\n")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    commit(root, "Fixture")
    return root


def commit(root: Path, message: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.test",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            message,
        ],
        cwd=root,
        check=True,
    )


def load(root: Path) -> dict[str, Any]:
    value: dict[str, Any] = json.loads((root / rc.MANIFEST).read_text())
    return value


def replace(root: Path, document: dict[str, Any]) -> None:
    # Rehash a caller forgery: a valid untrusted checksum must not grant approval.
    document.pop("manifest_sha256", None)
    document["manifest_sha256"] = canonical_hash(document)
    (root / rc.MANIFEST).write_text(json.dumps(document))


def test_proposal_verification_is_read_only_and_not_approval(repository: Path) -> None:
    result = rc.prepare(repository)
    before = (repository / rc.MANIFEST).read_bytes()
    assert rc.verify(repository) == result
    assert (repository / rc.MANIFEST).read_bytes() == before
    assert result["status"] == "proposal_verified"
    assert result["g4"] == "blocked"
    document = load(repository)
    assert document["source"]["status"] == "working_tree_proposal"
    assert document["source"]["git_reported_status"] == "clean"
    assert document["source"]["source_commit"] is None
    assert rc.MANIFEST not in document["source"]["files"]
    assert all(value is None for value in document["approved_release"].values())
    assert document["inputs"]["acceptance_criteria"] == {
        rc.CRITERIA: document["source"]["files"][rc.CRITERIA]
    }


def test_working_tree_does_not_claim_release_commit(repository: Path) -> None:
    (repository / "new.py").write_text("print('synthetic')\n")
    rc.prepare(repository)
    assert load(repository)["source"]["status"] == "working_tree_proposal"
    assert load(repository)["source"]["git_reported_status"] == "dirty"
    assert load(repository)["source"]["source_commit"] is None
    assert load(repository)["approved_release"]["commit"] is None


@pytest.mark.parametrize("change", ["modify", "delete", "add", "ignore", "commit"])
def test_source_drift_is_rejected(repository: Path, change: str) -> None:
    rc.prepare(repository)
    if change == "modify":
        (repository / "evals/scoring.py").write_text("changed scorer\n")
    elif change == "delete":
        (repository / "uv.lock").unlink()
    elif change == "add":
        (repository / "unexpected.py").write_text("new runtime source\n")
    elif change == "ignore":
        (repository / ".gitignore").write_text(".env\nsealed/\nqa/\nuv.lock\n")
    else:
        subprocess.run(["git", "add", rc.MANIFEST], cwd=repository, check=True)
        commit(repository, "Different Git identity")
    with pytest.raises(EvidenceError):
        rc.verify(repository)


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "frozen"),
        ("gate", {"id": "G4", "status": "passed", "release_ready": True}),
        ("approved_release", {"commit": "a" * 40}),
        ("owner_approved", True),
        ("limitations", []),
        ("inputs", {}),
    ],
)
def test_rehashed_claim_forgery_is_rejected(
    repository: Path, field: str, value: Any
) -> None:
    rc.prepare(repository)
    document = load(repository)
    document[field] = value
    replace(repository, document)
    with pytest.raises(EvidenceError, match="proposal_mismatch"):
        rc.verify(repository)


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".ENV",
        ".env.example/private",
        "sealed/tasks.json",
        "evals/validation/tasks.json",
        "qa/private.json",
        "docs/BACKLOG.json",
        "infra/account.tfvars.json",
        "infra/account.tfstate.backup",
        "DOCS/REPORTS/private.json",
        "AGENTS.md",
    ],
)
def test_private_candidate_rejected_before_content_read(
    repository: Path, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = repository / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("synthetic private marker, not actual protected content\n")
    subprocess.run(["git", "add", "-f", name], cwd=repository, check=True)
    reads: list[Path] = []
    original = Path.read_bytes

    def guarded_read(target: Path) -> bytes:
        reads.append(target)
        assert target != path, "private content was opened"
        return original(target)

    monkeypatch.setattr(Path, "read_bytes", guarded_read)
    with pytest.raises(EvidenceError, match="private_source_path"):
        rc.proposal(repository)
    assert reads == []


def test_ignored_tracked_file_rejected_before_hashing(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repository / ".gitignore").write_text("private.json\n")
    (repository / "private.json").write_text("synthetic marker")
    subprocess.run(["git", "add", "-f", "private.json"], cwd=repository, check=True)

    def forbidden_read(path: Path) -> bytes:
        raise AssertionError("Inventory must be checked before any source hashing")

    monkeypatch.setattr(Path, "read_bytes", forbidden_read)
    with pytest.raises(EvidenceError, match="ignored_tracked_source"):
        rc.proposal(repository)


def test_ignored_private_file_is_not_opened(repository: Path) -> None:
    (repository / ".env").write_text("synthetic ignored marker")
    rc.prepare(repository)
    assert ".env" not in load(repository)["source"]["files"]


@pytest.mark.parametrize(
    "target", ["source", "source_parent", "manifest", "output_parent"]
)
def test_symlinks_are_rejected(repository: Path, tmp_path: Path, target: str) -> None:
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    (outside / "content").write_text("synthetic outside marker")
    if target == "source":
        (repository / "linked.py").symlink_to(outside / "content")
    elif target == "source_parent":
        (outside / "new.py").write_text("synthetic outside marker")
        (repository / "linked").symlink_to(outside, target_is_directory=True)
    elif target == "manifest":
        (repository / rc.MANIFEST).symlink_to(outside / "content")
    else:
        (repository / rc.CRITERIA).unlink()
        (repository / "release").rmdir()
        (repository / "release").symlink_to(outside, target_is_directory=True)
    with pytest.raises(EvidenceError):
        rc.prepare(repository)
    assert (outside / "content").read_text() == "synthetic outside marker"


def test_manifest_overwrite_refused(repository: Path) -> None:
    rc.prepare(repository)
    original = (repository / rc.MANIFEST).read_bytes()
    with pytest.raises(EvidenceError, match="manifest_output_exists_or_symlink"):
        rc.prepare(repository)
    assert (repository / rc.MANIFEST).read_bytes() == original


def test_duplicate_json_and_traversal_inventory_are_rejected(repository: Path) -> None:
    rc.prepare(repository)
    document = load(repository)
    document["source"]["files"]["../outside"] = "b" * 64
    replace(repository, document)
    with pytest.raises(EvidenceError, match="proposal_mismatch"):
        rc.verify(repository)
    (repository / rc.MANIFEST).write_text('{"status":"proposed","status":"frozen"}')
    with pytest.raises(EvidenceError, match="duplicate_json_key"):
        rc.verify(repository)


def test_cli_has_no_freeze_command_and_reports_safe_failures(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(rc, "ROOT", repository)
    assert rc.main(["prepare"]) == 0
    assert json.loads(capsys.readouterr().out)["g4"] == "blocked"
    assert rc.main(["verify"]) == 0
    capsys.readouterr()
    (repository / "uv.lock").write_text("synthetic-secret-marker")
    assert rc.main(["verify"]) == 1
    output = capsys.readouterr().out
    assert json.loads(output) == {"status": "invalid_proposal", "g4": "blocked"}
    assert "synthetic-secret-marker" not in output
    with pytest.raises(SystemExit) as error:
        rc.main(["freeze"])
    assert error.value.code == 2


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_index_flags_cannot_hide_content_drift(repository: Path, flag: str) -> None:
    rc.prepare(repository)
    subprocess.run(["git", "update-index", flag, "uv.lock"], cwd=repository, check=True)
    (repository / "uv.lock").write_text("changed dependency input")
    with pytest.raises(EvidenceError, match="proposal_mismatch"):
        rc.verify(repository)
    snapshot = rc.source(repository)
    assert snapshot["source_commit"] is None
    assert snapshot["status"] == "working_tree_proposal"


def test_parent_repository_is_not_a_candidate_root(repository: Path) -> None:
    nested = repository / "nested"
    nested.mkdir()
    with pytest.raises(EvidenceError, match="source_root_is_not_repository_root"):
        rc.proposal(nested)
