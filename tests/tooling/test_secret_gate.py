"""Exercise the gate's finding, clean-tree and detector-failure exit behavior."""

import ast
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    source = Path(__file__).resolve().parents[2] / "scripts/check_secrets.py"
    shutil.copyfile(source, scripts / source.name)
    return tmp_path


def run_gate(
    repository: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(repository / "scripts/check_secrets.py")],
        cwd=repository,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_clean_repository_passes(repository: Path) -> None:
    result = run_gate(repository)
    assert result.returncode == 0, result.stderr
    assert '"findings": []' in result.stdout


def test_untracked_secret_marker_fails_without_disclosure(repository: Path) -> None:
    marker = "-----BEGIN " + "RSA PRIVATE KEY-----"
    (repository / "accidental.txt").write_text(marker + "\n")
    result = run_gate(repository)
    assert result.returncode == 1
    assert "accidental.txt" in result.stdout
    assert marker not in result.stdout + result.stderr
    assert "hashed_secret" not in result.stdout


def test_detector_failure_cannot_pass(repository: Path) -> None:
    executable = repository / "detect-secrets"
    executable.write_text("#!/bin/sh\nexit 2\n")
    executable.chmod(0o755)
    env = dict(os.environ, PATH=str(repository) + os.pathsep + os.environ["PATH"])
    result = run_gate(repository, env)
    assert result.returncode != 0
    assert '"findings": []' not in result.stdout


def write_evidence(repository: Path, value: object) -> None:
    folder = repository / "docs/evidence/N03"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "hashes.json").write_text(json.dumps(value, indent=2) + "\n")


def test_historical_file_digest_is_narrowly_classified(repository: Path) -> None:
    checksum = hashlib.sha256(b"Historical public document.").hexdigest()
    write_evidence(repository, {"files": {"docs/old.md": checksum}})
    result = run_gate(repository)
    assert result.returncode == 0, result.stderr + result.stdout
    assert json.loads(result.stdout)["metadata_exemptions"] == {
        "declared_file_sha256": 1
    }


def test_embedded_content_digest_is_verified(repository: Path) -> None:
    content = "Public snapshot.\n"
    checksum = hashlib.sha256(content.encode()).hexdigest()
    write_evidence(
        repository, {"files": {"docs/old.md": {"sha256": checksum, "content": content}}}
    )
    result = run_gate(repository)
    assert result.returncode == 0, result.stderr + result.stdout
    assert json.loads(result.stdout)["metadata_exemptions"] == {
        "verified_embedded_content_sha256": 1
    }


def test_unrelated_same_digest_field_is_not_exempted(repository: Path) -> None:
    content = "Public snapshot.\n"
    checksum = hashlib.sha256(content.encode()).hexdigest()
    write_evidence(
        repository,
        {
            "files": {"docs/old.md": {"sha256": checksum, "content": content}},
            "unrelated_config": {"sha256": checksum},
        },
    )
    assert run_gate(repository).returncode == 1


def test_duplicate_authorized_snapshot_digests_remain_exempted(
    repository: Path,
) -> None:
    content = "Public snapshot.\n"
    checksum = hashlib.sha256(content.encode()).hexdigest()
    write_evidence(
        repository,
        {
            "files": {
                "docs/first.md": {"sha256": checksum, "content": content},
                "docs/second.md": {"sha256": checksum, "content": content},
            }
        },
    )
    result = run_gate(repository)
    assert result.returncode == 0, result.stderr + result.stdout
    # The detector can deduplicate the same candidate within a file.
    assert (
        json.loads(result.stdout)["metadata_exemptions"][
            "verified_embedded_content_sha256"
        ]
        >= 1
    )


def test_ambiguous_digest_classifications_remain_findings(repository: Path) -> None:
    content = "Public snapshot.\n"
    checksum = hashlib.sha256(content.encode()).hexdigest()
    write_evidence(
        repository,
        {
            "files": {"docs/old.md": {"sha256": checksum, "content": content}},
            "review_guide": {"file": "docs/guide.md", "sha256": checksum},
        },
    )
    assert run_gate(repository).returncode == 1


def test_compact_metadata_cannot_mask_an_unrelated_occurrence(repository: Path) -> None:
    content = "Public snapshot.\n"
    checksum = hashlib.sha256(content.encode()).hexdigest()
    folder = repository / "docs/evidence/N03"
    folder.mkdir(parents=True)
    compact_files = json.dumps(
        {"docs/old.md": {"sha256": checksum, "content": content}}
    )
    (folder / "hashes.json").write_text(
        '{\n  "unrelated_config": {\n    "sha256": '
        + json.dumps(checksum)
        + '\n  },\n  "files": '
        + compact_files
        + "\n}\n"
    )
    assert run_gate(repository).returncode == 1


def test_duplicate_json_keys_cannot_receive_metadata_exemptions(
    repository: Path,
) -> None:
    checksum = hashlib.sha256(b"Historical public document.").hexdigest()
    folder = repository / "docs/evidence/N03"
    folder.mkdir(parents=True)
    property_line = '    "docs/old.md": ' + json.dumps(checksum)
    (folder / "hashes.json").write_text(
        '{\n  "files": {\n' + property_line + ",\n" + property_line + "\n  }\n}\n"
    )
    assert run_gate(repository).returncode == 1


def test_historical_absolute_file_digest_is_portable(repository: Path) -> None:
    checksum = hashlib.sha256(b"Historical public document.").hexdigest()
    write_evidence(repository, {"files": {"/old/workspace/docs/old.md": checksum}})
    assert run_gate(repository).returncode == 0


def test_escaped_historical_environment_path_is_not_a_secret(repository: Path) -> None:
    folder = repository / "docs/evidence/N03"
    folder.mkdir(parents=True)
    (folder / "environment.json").write_text(
        json.dumps(
            {
                "node_id": "N03",
                "project_root": "/old/\u5de5\u4f5c\u7a7a\u95f4/Project_Archive_Kit",
            },
            indent=2,
        )
    )
    assert run_gate(repository).returncode == 0


def test_invalid_snapshot_digest_still_fails(repository: Path) -> None:
    checksum = hashlib.sha256(b"Different content.").hexdigest()
    write_evidence(
        repository,
        {"files": {"docs/old.md": {"sha256": checksum, "content": "Actual snapshot."}}},
    )
    assert run_gate(repository).returncode == 1


def test_hex_password_is_not_hidden_by_file_hash_metadata(repository: Path) -> None:
    checksum = hashlib.sha256(b"Public document.").hexdigest()
    write_evidence(
        repository,
        {"files": {"docs/old.md": checksum}, "password": checksum},
    )
    result = run_gate(repository)
    assert result.returncode == 1
    assert checksum not in result.stdout + result.stderr


def test_hash_named_field_outside_metadata_remains_a_finding(repository: Path) -> None:
    checksum = hashlib.sha256(b"Synthetic high entropy fixture.").hexdigest()
    (repository / "config.json").write_text(json.dumps({"sha256": checksum}, indent=2))
    assert run_gate(repository).returncode == 1


def test_secret_inside_snapshot_content_is_not_excluded(repository: Path) -> None:
    content = "-----BEGIN " + "RSA PRIVATE KEY-----"
    checksum = hashlib.sha256(content.encode()).hexdigest()
    write_evidence(
        repository, {"files": {"docs/old.md": {"sha256": checksum, "content": content}}}
    )
    result = run_gate(repository)
    assert result.returncode == 1
    assert content not in result.stdout + result.stderr


def test_filename_cannot_inject_scanner_options(repository: Path) -> None:
    (repository / "--exclude-lines=.*").write_text("")
    (repository / "accidental.txt").write_text("-----BEGIN " + "RSA PRIVATE KEY-----\n")
    assert run_gate(repository).returncode == 1


def test_zero_exit_with_scanner_warning_cannot_pass(repository: Path) -> None:
    executable = repository / "detect-secrets"
    executable.write_text(
        "#!/bin/sh\n"
        "echo 'Unable to open selected input' >&2\n"
        "echo '{\"results\": {}}'\n"
        "exit 0\n"
    )
    executable.chmod(0o755)
    env = dict(os.environ, PATH=str(repository) + os.pathsep + os.environ["PATH"])
    result = run_gate(repository, env)
    assert result.returncode == 2
    assert "Unable to open" not in result.stdout + result.stderr
    assert '"findings": []' not in result.stdout


def npm_lock_fixture() -> tuple[dict[str, Any], str]:
    sri = (
        "sha512-"
        + base64.b64encode(hashlib.sha512(b"Public npm tarball.").digest()).decode()
    )
    return {
        "name": "public-fixture",
        "version": "1.0.0",
        "lockfileVersion": 3,
        "packages": {
            "": {"name": "public-fixture", "version": "1.0.0"},
            "node_modules/@fixture/example": {
                "version": "1.2.3",
                "resolved": "https://registry.npmjs.org/@fixture/example/-/example-1.2.3.tgz",
                "integrity": sri,
            },
        },
    }, sri


def npm_snapshot(content: str) -> dict[str, Any]:
    return {
        "files": {
            "frontend/package-lock.json": {
                "sha256": hashlib.sha256(content.encode()).hexdigest(),
                "content": content,
            }
        }
    }


def test_verified_lock_snapshot_scans_decoded_content(repository: Path) -> None:
    lock, _ = npm_lock_fixture()
    write_evidence(repository, npm_snapshot(json.dumps(lock, indent=2) + "\n"))
    result = run_gate(repository)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["decoded_lock_snapshots"] == 1
    assert report["metadata_exemptions"]["declared_npm_sha512_integrity"] == 2


def test_lock_snapshot_unknown_field_secret_is_scanned_without_disclosure(
    repository: Path,
) -> None:
    lock, _ = npm_lock_fixture()
    marker = "-----BEGIN " + "RSA PRIVATE KEY-----"
    lock["unrelated_config"] = {"credential": marker}
    write_evidence(repository, npm_snapshot(json.dumps(lock, indent=2) + "\n"))
    result = run_gate(repository)
    assert result.returncode == 1
    assert "::files/frontend/package-lock.json" in result.stdout
    assert marker not in result.stdout + result.stderr
    assert "hashed_secret" not in result.stdout


def test_lock_snapshot_incorrect_sha_cannot_receive_sri_exemption(
    repository: Path,
) -> None:
    lock, _ = npm_lock_fixture()
    snapshot = npm_snapshot(json.dumps(lock, indent=2) + "\n")
    snapshot["files"]["frontend/package-lock.json"]["sha256"] = "0" * 64
    write_evidence(repository, snapshot)
    assert run_gate(repository).returncode == 2


@pytest.mark.parametrize("invalid", ["length", "encoding", "url", "version", "schema"])
def test_invalid_lock_integrity_context_stays_a_finding(
    repository: Path, invalid: str
) -> None:
    lock, sri = npm_lock_fixture()
    entry = lock["packages"]["node_modules/@fixture/example"]
    if invalid == "length":
        entry["integrity"] = (
            "sha512-"
            + base64.b64encode(hashlib.sha256(b"Invalid SRI length.").digest()).decode()
        )
    elif invalid == "encoding":
        entry["integrity"] = sri[:-2] + "AA"
    elif invalid == "url":
        entry["resolved"] = "https://example.invalid/example-1.2.3.tgz"
    elif invalid == "version":
        entry["version"] = "1.2.4"
    else:
        lock["lockfileVersion"] = 2
    write_evidence(repository, npm_snapshot(json.dumps(lock, indent=2) + "\n"))
    assert run_gate(repository).returncode == 1


@pytest.mark.parametrize("location", ["inner", "wrapper", "wrapper_content", "key"])
def test_ambiguous_sri_reuse_cannot_piggyback_on_verified_snapshot(
    repository: Path, location: str
) -> None:
    lock, sri = npm_lock_fixture()
    if location == "inner":
        lock["unrelated_config"] = {"integrity": sri}
    elif location == "key":
        lock[sri] = "unrelated property"
    content = json.dumps(lock, indent=2) + "\n"
    snapshot = npm_snapshot(content)
    if location == "wrapper":
        snapshot["unrelated_config"] = {"integrity": sri}
    elif location == "wrapper_content":
        snapshot["unrelated_config"] = {"content": content}
    write_evidence(repository, snapshot)
    assert run_gate(repository).returncode == 1


def test_lock_snapshot_duplicate_json_keys_fail_closed(repository: Path) -> None:
    lock, sri = npm_lock_fixture()
    content = json.dumps(lock, indent=2) + "\n"
    property_text = '"integrity": ' + json.dumps(sri)
    content = content.replace(
        property_text, property_text + ",\n      " + property_text
    )
    write_evidence(repository, npm_snapshot(content))
    assert run_gate(repository).returncode == 2


@pytest.mark.parametrize("location", ["value", "key"])
def test_unicode_escaped_inner_sri_reuse_is_not_exempted(
    repository: Path, location: str
) -> None:
    lock, sri = npm_lock_fixture()
    escaped = '"' + "".join(f"\\u{ord(character):04x}" for character in sri) + '"'
    if location == "value":
        lock["unrelated_config"] = sri
        original = '"unrelated_config": ' + json.dumps(sri)
        replacement = '"unrelated_config": ' + escaped
    else:
        lock[sri] = "unrelated property"
        original = json.dumps(sri) + ': "unrelated property"'
        replacement = escaped + ': "unrelated property"'
    content = (json.dumps(lock, indent=2) + "\n").replace(original, replacement)
    write_evidence(repository, npm_snapshot(content))
    assert run_gate(repository).returncode == 1


def test_sri_exception_does_not_exempt_a_credential_detector(repository: Path) -> None:
    lock, sri = npm_lock_fixture()
    write_evidence(repository, npm_snapshot(json.dumps(lock, indent=2) + "\n"))
    evidence = repository / "docs/evidence/N03/hashes.json"
    number = next(
        number
        for number, line in enumerate(evidence.read_text().splitlines(), 1)
        if '"content":' in line
    )
    executable = repository / "detect-secrets"
    results = {
        "docs/evidence/N03/hashes.json": [
            {
                "line_number": number,
                "hashed_secret": hashlib.sha1((sri + "\\").encode()).hexdigest(),
                "type": "Secret Keyword",
            }
        ]
    }
    executable.write_text(
        "#!/bin/sh\n"
        'case "$PWD" in\n'
        f"  {repository}) echo '{json.dumps({'results': results})}' ;;\n"
        "  *) echo '{\"results\": {}}' ;;\n"
        "esac\n"
    )
    executable.chmod(0o755)
    env = dict(os.environ, PATH=str(repository) + os.pathsep + os.environ["PATH"])
    result = run_gate(repository, env)
    assert result.returncode == 1
    assert '"type": "Secret Keyword"' in result.stdout


def write_public_pin(
    repository: Path,
    *,
    name: str = "backend/app/retrieval/config.py",
    variable: str = "SOURCE_MANIFEST_SHA256",
) -> tuple[Path, Path, str]:
    target_name = (
        "data/processed/n05/manifest.json"
        if variable == "SOURCE_MANIFEST_SHA256"
        else "data/retrieval/n10-dev-v1.json"
    )
    target = repository / target_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('{"public": "synthetic retrieval provenance"}\n')
    checksum = hashlib.sha256(target.read_bytes()).hexdigest()
    code = repository / name
    code.parent.mkdir(parents=True, exist_ok=True)
    code.write_text(f'{variable} = "{checksum}"\n')
    return code, target, checksum


@pytest.mark.parametrize(
    "name,variable",
    [
        ("backend/app/retrieval/config.py", "SOURCE_MANIFEST_SHA256"),
        ("backend/app/retrieval/lab.py", "FIXTURE_SHA256"),
        ("tests/data/test_n10_corpus.py", "FIXTURE_SHA256"),
    ],
)
def test_actual_public_source_pin_is_narrowly_verified(
    repository: Path, name: str, variable: str
) -> None:
    write_public_pin(repository, name=name, variable=variable)
    result = run_gate(repository)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["metadata_exemptions"] == {
        "verified_public_source_sha256": 1
    }


@pytest.mark.parametrize(
    "fault",
    [
        "source_changed",
        "wrong_name",
        "reuse",
        "escaped_reuse",
        "concat_reuse",
        "reassignment",
        "symlink",
        "parent_symlink",
        "unknown_path",
    ],
)
def test_unverified_or_ambiguous_source_pin_is_not_exempt(
    repository: Path, fault: str
) -> None:
    code, target, checksum = write_public_pin(repository)
    if fault == "source_changed":
        target.write_text("Different bytes.\n")
    elif fault == "wrong_name":
        code.write_text(f'API_PASSWORD = "{checksum}"\n')
    elif fault in {"reuse", "escaped_reuse", "concat_reuse"}:
        representation = checksum
        if fault == "escaped_reuse":
            representation = "".join(f"\\u{ord(c):04x}" for c in checksum)
        if fault == "concat_reuse":
            representation = checksum[:32] + '" "' + checksum[32:]
        with code.open("a") as handle:
            handle.write(f'API_PASSWORD = "{representation}"\n')
    elif fault == "reassignment":
        with code.open("a") as handle:
            handle.write('SOURCE_MANIFEST_SHA256 = "rebound"\n')
    elif fault == "unknown_path":
        code.rename(code.with_name("unknown.py"))
    elif fault == "symlink":
        saved = target.with_suffix(".public")
        target.rename(saved)
        target.symlink_to(saved.name)
    else:
        old_parent = target.parent
        saved_parent = old_parent.with_name("alternate")
        old_parent.rename(saved_parent)
        old_parent.symlink_to(saved_parent.name, target_is_directory=True)
    result = run_gate(repository)
    assert result.returncode != 0, result.stdout + result.stderr


def test_verified_source_pin_does_not_hide_other_secret(repository: Path) -> None:
    code, _, _ = write_public_pin(repository)
    marker = "-----BEGIN " + "RSA PRIVATE KEY-----"
    with code.open("a") as handle:
        handle.write(f'KEY = "{marker}"\n')
    result = run_gate(repository)
    assert result.returncode == 1
    assert '"findings": []' not in result.stdout


def test_malformed_pinned_code_fails_without_printing_source(repository: Path) -> None:
    code, _, checksum = write_public_pin(repository)
    marker = "-----BEGIN " + "RSA PRIVATE KEY-----"
    with code.open("a") as handle:
        handle.write(f'SECRET = "{marker}\n')
    result = run_gate(repository)
    assert result.returncode == 2
    assert marker not in result.stdout + result.stderr
    assert checksum not in result.stdout + result.stderr
    assert "Secret scan could not complete safely" in result.stdout


def write_semantic_manifest(repository: Path) -> tuple[Path, dict[str, Any]]:
    source = Path(__file__).resolve().parents[2] / "data/retrieval/n13-model.json"
    value = json.loads(source.read_text(encoding="utf-8"))
    target = repository / "data/retrieval/n13-model.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, indent=2) + "\n")
    return target, value


def write_hybrid_comparison(repository: Path) -> Path:
    root = Path(__file__).resolve().parents[2]
    target = repository / "backend/app/retrieval/hybrid_lab.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((root / "backend/app/retrieval/hybrid_lab.py").read_bytes())
    fixture = repository / "evals/retrieval/n13-dev-v1.json"
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_bytes((root / "evals/retrieval/n13-dev-v1.json").read_bytes())
    return target


def test_exact_semantic_metadata_classifies_without_claiming_asset_verification(
    repository: Path,
) -> None:
    write_semantic_manifest(repository)
    result = run_gate(repository)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["metadata_exemptions"] == {
        "declared_upstream_model_revision": 1,
        "declared_upstream_model_asset_sha256": 6,
    }
    assert not (repository / "qa/models/n13").exists()


def test_frozen_hybrid_source_hash_and_both_model_projections_are_recomputed(
    repository: Path,
) -> None:
    write_semantic_manifest(repository)
    write_hybrid_comparison(repository)
    result = run_gate(repository)
    assert result.returncode == 0, result.stdout + result.stderr
    classified = json.loads(result.stdout)["metadata_exemptions"]
    assert classified["verified_public_source_sha256"] == 1
    assert classified["verified_semantic_configuration_sha256"] == 1
    assert classified["verified_prior_semantic_projection_sha256"] == 1


@pytest.mark.parametrize(
    "change", ["source", "size_bool", "unknown_root", "unknown_asset", "duplicate_key"]
)
def test_malformed_semantic_provenance_never_receives_a_digest_exception(
    repository: Path, change: str
) -> None:
    target, value = write_semantic_manifest(repository)
    if change == "source":
        value["assets"]["model.onnx"]["url"] = "https://example.invalid/model.onnx"
    elif change == "size_bool":
        value["assets"]["model.onnx"]["bytes"] = True
    elif change == "unknown_root":
        value["unrecognized"] = "metadata"
    elif change == "unknown_asset":
        value["assets"]["model.onnx"]["unrecognized"] = "metadata"
    content = json.dumps(value, indent=2) + "\n"
    if change == "duplicate_key":
        content = content.replace(
            '  "dimensions": 384,', '  "dimensions": 384,\n  "dimensions": 384,'
        )
    target.write_text(content)
    result = run_gate(repository)
    assert result.returncode == 1, result.stdout + result.stderr
    assert json.loads(result.stdout)["metadata_exemptions"] == {}


@pytest.mark.parametrize("escaped", [False, True])
def test_semantic_asset_digest_reused_in_prose_remains_a_finding(
    repository: Path, escaped: bool
) -> None:
    target, value = write_semantic_manifest(repository)
    checksum = value["assets"]["model.onnx"]["sha256"]
    value["source_check"] = "Unrelated value: " + checksum
    content = json.dumps(value, indent=2) + "\n"
    if escaped:
        content = content.replace(
            "Unrelated value: " + checksum,
            "Unrelated value: " + "".join(f"\\u{ord(c):04x}" for c in checksum),
        )
    target.write_text(content)
    result = run_gate(repository)
    assert result.returncode == 1
    assert checksum not in result.stdout + result.stderr


def test_semantic_revision_reused_outside_canonical_urls_remains_a_finding(
    repository: Path,
) -> None:
    target, value = write_semantic_manifest(repository)
    value["source_check"] = "Unrelated value: " + value["revision"]
    target.write_text(json.dumps(value, indent=2) + "\n")
    result = run_gate(repository)
    assert result.returncode == 1
    assert "declared_upstream_model_revision" not in result.stdout


def test_same_asset_digest_for_different_sources_is_not_ambiguous_permission(
    repository: Path,
) -> None:
    target, value = write_semantic_manifest(repository)
    value["assets"]["tokenizer.json"]["sha256"] = value["assets"]["model.onnx"][
        "sha256"
    ]
    target.write_text(json.dumps(value, indent=2) + "\n")
    assert run_gate(repository).returncode == 1


@pytest.mark.parametrize(
    "change", ["fixture", "current_config", "history_claim", "reused_pin"]
)
def test_hybrid_hash_permission_fails_for_drift_or_ambiguous_history(
    repository: Path, change: str
) -> None:
    write_semantic_manifest(repository)
    source = write_hybrid_comparison(repository)
    if change == "fixture":
        fixture = repository / "evals/retrieval/n13-dev-v1.json"
        fixture.write_bytes(fixture.read_bytes() + b" ")
    elif change == "current_config":
        target = repository / "data/retrieval/n13-model.json"
        value = json.loads(target.read_text())
        value["assets"]["model.onnx"]["sha256"] = hashlib.sha256(
            b"different weights"
        ).hexdigest()
        target.write_text(json.dumps(value, indent=2) + "\n")
    elif change == "history_claim":
        source.write_text(
            source.read_text().replace(
                '"evaluation_executed_before_change": False',
                '"evaluation_executed_before_change": True',
            )
        )
    else:
        # An escaped second literal cannot exploit a detector's deduplication.
        tree = ast.parse(source.read_text())
        pin = next(
            node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and getattr(node.targets[0], "id", None) == "FROZEN_MODEL_CONFIG_SHA256"
        )
        assert isinstance(pin, str)
        escaped = "".join(f"\\u{ord(c):04x}" for c in pin)
        source.write_text(source.read_text() + '\nunrelated = "' + escaped + '"\n')
    result = run_gate(repository)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "hybrid_lab.py" in result.stdout


def write_n17_oracle_pins(repository: Path) -> tuple[Path, Path, str, str]:
    source = repository / "data/processed/n05"
    source.mkdir(parents=True)
    orders = source / "orders.jsonl"
    orders.write_text('{"public":"synthetic orders"}\n')
    manifest = source / "manifest.json"
    manifest.write_text('{"public":"synthetic manifest"}\n')
    order_digest = hashlib.sha256(orders.read_bytes()).hexdigest()
    manifest_digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    code = repository / "tests/data/n17_oracle.py"
    code.parent.mkdir(parents=True)
    code.write_text(
        f'ORDERS_SHA256 = "{order_digest}"\nMANIFEST_SHA256 = "{manifest_digest}"\n'
    )
    return code, orders, order_digest, manifest_digest


def test_multiple_public_source_pins_are_verified_individually(
    repository: Path,
) -> None:
    write_n17_oracle_pins(repository)
    result = run_gate(repository)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["metadata_exemptions"] == {
        "verified_public_source_sha256": 2
    }


@pytest.mark.parametrize(
    "fault",
    [
        "source_changed",
        "hash_changed",
        "duplicate",
        "escaped",
        "bytes",
        "concat",
        "rebind",
    ],
)
def test_multiple_pins_do_not_mask_one_unverified_or_reused_pin(
    repository: Path, fault: str
) -> None:
    code, orders, digest, _ = write_n17_oracle_pins(repository)
    content = code.read_text()
    if fault == "source_changed":
        orders.write_text("Changed public rows.\n")
    elif fault == "hash_changed":
        content = content.replace(digest, hashlib.sha256(b"Wrong bytes.").hexdigest())
    elif fault == "rebind":
        content += 'ORDERS_SHA256 = "changed"\n'
    else:
        representation = digest
        if fault == "escaped":
            representation = "".join(f"\\u{ord(c):04x}" for c in digest)
        elif fault == "concat":
            representation = digest[:32] + '" "' + digest[32:]
        prefix = ""
        if fault == "bytes":
            representation = "".join(f"\\x{ord(c):02x}" for c in digest)
            prefix = "b"
        content += f'UNRELATED = {prefix}"{representation}"\n'
    code.write_text(content)
    result = run_gate(repository)
    assert result.returncode == 1, result.stdout + result.stderr
    # The other independently verified pin does not authorize this finding.
    assert json.loads(result.stdout)["metadata_exemptions"] == {
        "verified_public_source_sha256": 1
    }
    assert digest not in result.stdout + result.stderr


def write_n17_migration_pin(repository: Path) -> tuple[Path, Path, str]:
    original = Path(__file__).resolve().parents[2]
    name = "backend/migrations/versions/0009_operational_metrics.py"
    code = repository / name
    code.parent.mkdir(parents=True)
    code.write_bytes((original / name).read_bytes())
    source = repository / "data/processed/n05/manifest.json"
    source.parent.mkdir(parents=True)
    source.write_bytes((original / "data/processed/n05/manifest.json").read_bytes())
    return code, source, hashlib.sha256(source.read_bytes()).hexdigest()


def test_exact_migration_manifest_comparison_is_verified(repository: Path) -> None:
    write_n17_migration_pin(repository)
    result = run_gate(repository)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["metadata_exemptions"] == {
        "verified_public_source_sha256": 1
    }


@pytest.mark.parametrize(
    "fault",
    [
        "source_changed",
        "hash_changed",
        "python_duplicate",
        "python_escaped",
        "python_bytes",
        "sql_duplicate",
        "sql_escaped",
        "sql_unicode",
        "sql_concat",
        "sql_adjacent",
        "wrong_comparison",
        "wrong_function",
        "wrapped_execute",
    ],
)
def test_migration_digest_context_or_ambiguous_reuse_stays_a_finding(
    repository: Path, fault: str
) -> None:
    code, source, digest = write_n17_migration_pin(repository)
    content = code.read_text()
    if fault == "source_changed":
        source.write_bytes(source.read_bytes() + b" ")
    elif fault == "hash_changed":
        content = content.replace(digest, hashlib.sha256(b"Wrong bytes.").hexdigest())
    elif fault in {"python_duplicate", "python_escaped", "python_bytes"}:
        representation = digest
        if fault == "python_escaped":
            representation = "".join(f"\\u{ord(c):04x}" for c in digest)
        prefix = ""
        if fault == "python_bytes":
            representation = "".join(f"\\x{ord(c):02x}" for c in digest)
            prefix = "b"
        content += f'UNRELATED = {prefix}"{representation}"\n'
    elif fault.startswith("sql_"):
        literal = f"'{digest}'"
        if fault == "sql_escaped":
            literal = "E'" + "".join(f"\\x{ord(c):02x}" for c in digest) + "'"
        elif fault == "sql_unicode":
            literal = (
                "U&'" + "".join(f"!{ord(c):04x}" for c in digest) + "' UESCAPE '!'"
            )
        elif fault in {"sql_concat", "sql_adjacent"}:
            separator = " || " if fault == "sql_concat" else "\n"
            literal = f"'{digest[:32]}'{separator}'{digest[32:]}'"
        content = content.replace("END $$;", f"PERFORM {literal};\nEND $$;")
    elif fault == "wrong_comparison":
        content = content.replace("OR fi.manifest_sha256<>", "OR fi.password<>")
    elif fault == "wrong_function":
        content = content.replace("def upgrade()", "def unrelated()")
    else:
        content = content.replace('""")', '""" + "")')
    code.write_text(content)
    result = run_gate(repository)
    assert result.returncode == 1, result.stdout + result.stderr
    assert json.loads(result.stdout)["metadata_exemptions"] == {}
    assert digest not in result.stdout + result.stderr


@pytest.mark.parametrize("location", ["migration", "oracle"])
def test_n17_pin_classification_never_hides_an_extra_secret(
    repository: Path, location: str
) -> None:
    if location == "migration":
        code, _, _ = write_n17_migration_pin(repository)
    else:
        code, _, _, _ = write_n17_oracle_pins(repository)
    marker = "-----BEGIN " + "RSA PRIVATE KEY-----"
    code.write_text(code.read_text() + f'EXTRA_KEY = "{marker}"\n')
    result = run_gate(repository)
    assert result.returncode == 1
    assert marker not in result.stdout + result.stderr
    assert any(
        item["type"] == "Private Key" for item in json.loads(result.stdout)["findings"]
    )


def test_migration_pin_does_not_exempt_another_detector_type(repository: Path) -> None:
    code, _, digest = write_n17_migration_pin(repository)
    number = next(
        i for i, line in enumerate(code.read_text().splitlines(), 1) if digest in line
    )
    result = {
        "results": {
            str(code.relative_to(repository)): [
                {
                    "line_number": number,
                    "hashed_secret": hashlib.sha1(digest.encode()).hexdigest(),
                    "type": "Secret Keyword",
                }
            ]
        }
    }
    executable = repository / "detect-secrets"
    executable.write_text("#!/bin/sh\necho '" + json.dumps(result) + "'\n")
    executable.chmod(0o755)
    env = dict(os.environ, PATH=str(repository) + os.pathsep + os.environ["PATH"])
    scanned = run_gate(repository, env)
    assert scanned.returncode == 1
    assert '"type": "Secret Keyword"' in scanned.stdout
