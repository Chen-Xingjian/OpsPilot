"""Keep source-verified proposal metadata separate from secret findings."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from scripts import check_secrets as gate
from scripts import rc_manifest as rc
from scripts.release_gate import canonical_hash


@pytest.fixture
def candidate(tmp_path: Path) -> Path:
    root = tmp_path.resolve() / "source"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name in rc.ANCHORS:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        content = "# Synthetic public source.\n" if path.suffix == ".py" else "{}\n"
        path.write_text(content)
    (root / ".gitignore").write_text(".env\nsealed/\nqa/\n")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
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
            "Synthetic fixture",
        ],
        cwd=root,
        check=True,
    )
    rc.prepare(root)
    return root


def rewrite(root: Path, document: dict[str, Any]) -> None:
    document.pop("manifest_sha256", None)
    document["manifest_sha256"] = canonical_hash(document)
    (root / rc.MANIFEST).write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n"
    )


def test_actual_detector_proposal_digests_are_individually_verified(
    candidate: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    )
    findings = gate.scan_files(candidate, [rc.MANIFEST])[rc.MANIFEST]
    candidates = gate.rc_metadata_candidates(candidate, rc.MANIFEST)
    assert findings
    assert all(
        finding["type"] == "Hex High Entropy String"
        and (finding["line_number"], finding["hashed_secret"]) in candidates
        for finding in findings
    )
    assert set(candidates.values()) == {"verified_rc_proposal_digest"}
    assert gate.rc_metadata_candidates(candidate, "unrelated.json") == {}


@pytest.mark.parametrize(
    "fault",
    [
        "source_changed",
        "source_added",
        "source_deleted",
        "forged_gate",
        "unknown_reuse",
        "wrong_hash",
        "escaped",
        "duplicate_key",
        "compact",
    ],
)
def test_invalid_or_ambiguous_manifest_has_no_digest_exception(
    candidate: Path, fault: str
) -> None:
    path = candidate / rc.MANIFEST
    document = json.loads(path.read_text())
    if fault == "source_changed":
        (candidate / "uv.lock").write_text("Changed dependencies.\n")
    elif fault == "source_added":
        (candidate / "new.py").write_text("# New source.\n")
    elif fault == "source_deleted":
        (candidate / "uv.lock").unlink()
    elif fault == "forged_gate":
        document["gate"]["status"] = "passed"
        rewrite(candidate, document)
    elif fault == "unknown_reuse":
        document["unrelated_secret"] = document["source"]["tree_sha256"]
        rewrite(candidate, document)
    elif fault == "wrong_hash":
        document["source"]["files"]["uv.lock"] = hashlib.sha256(
            b"Wrong bytes"
        ).hexdigest()
        rewrite(candidate, document)
    elif fault == "escaped":
        digest = document["source"]["tree_sha256"]
        path.write_text(
            path.read_text().replace(
                digest, "".join(f"\\u{ord(c):04x}" for c in digest)
            )
        )
    elif fault == "duplicate_key":
        path.write_text('{"status":"proposed",' + path.read_text()[1:])
    else:
        path.write_text(json.dumps(document))
    assert gate.rc_metadata_candidates(candidate, rc.MANIFEST) == {}


def test_rc_digest_does_not_exempt_another_detector_type(
    candidate: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    candidates = gate.rc_metadata_candidates(candidate, rc.MANIFEST)
    (number, fingerprint), _ = next(iter(candidates.items()))
    monkeypatch.setattr(gate, "__file__", str(candidate / "scripts/check_secrets.py"))
    monkeypatch.setattr(
        gate,
        "scan_files",
        lambda root, files: {
            rc.MANIFEST: [
                {
                    "line_number": number,
                    "hashed_secret": fingerprint,
                    "type": "Secret Keyword",
                }
            ]
        },
    )
    assert gate.main() == 1
    output = json.loads(capsys.readouterr().out)
    assert output["metadata_exemptions"] == {}
    assert output["findings"][0]["type"] == "Secret Keyword"


def test_digest_classification_never_hides_a_source_secret(
    candidate: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    marker = "-----BEGIN " + "RSA PRIVATE KEY-----"
    (candidate / "accidental.txt").write_text(marker + "\n")
    (candidate / rc.MANIFEST).unlink()
    rc.prepare(candidate)
    monkeypatch.setenv(
        "PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    )
    monkeypatch.setattr(gate, "__file__", str(candidate / "scripts/check_secrets.py"))
    assert gate.main() == 1
    output = capsys.readouterr().out
    assert marker not in output
    result = json.loads(output)
    assert result["metadata_exemptions"]["verified_rc_proposal_digest"] > 0
    assert any(item["type"] == "Private Key" for item in result["findings"])


def test_direct_scanner_resolves_own_verifier_without_pythonpath(
    candidate: Path, tmp_path: Path
) -> None:
    original = Path(rc.__file__).resolve().parents[1]
    (candidate / "scripts").mkdir()
    for name in (
        "scripts/check_secrets.py",
        "scripts/rc_manifest.py",
        "scripts/release_gate.py",
        "scripts/setup_container_tools.py",
    ):
        (candidate / name).write_bytes((original / name).read_bytes())
    (candidate / rc.MANIFEST).unlink()
    rc.prepare(candidate)
    environment = {
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    result = subprocess.run(
        [sys.executable, str(candidate / "scripts/check_secrets.py")],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["findings"] == []
    assert report["metadata_exemptions"]["verified_rc_proposal_digest"] > 0
