"""Attack evidence bindings and release denials using owned synthetic fixtures."""

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from scripts.release_gate import (
    SCANNER_HASHES,
    EvidenceError,
    artifact,
    canonical_hash,
    read_json,
    sha256,
    source_snapshot,
    validate_bundle,
)

NOW = datetime(2026, 10, 29, 2, 0, tzinfo=UTC)


def write(path: Path, value: object) -> dict[str, str]:
    path.write_text(json.dumps(value))
    return {"path": path.name, "sha256": sha256(path.read_bytes())}


@pytest.fixture
def candidate(tmp_path: Path) -> tuple[Path, Path, dict[str, Any]]:
    root = tmp_path.resolve() / "source"
    output = tmp_path.resolve() / "evidence"
    root.mkdir()
    output.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "app.py").write_text("print('synthetic')\n")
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
    source = source_snapshot(root)
    bundle: dict[str, Any] = {
        "schema_version": 1,
        "created_at": NOW.isoformat(),
        "source": source,
        "platform": "linux/amd64",
        "images": {},
    }
    for index, name in enumerate(("api", "web", "builder"), 1):
        image_id = "sha256:" + str(index) * 64
        inspect = [
            {
                "Id": image_id,
                "Os": "linux",
                "Architecture": "amd64",
                "Config": {
                    "Labels": {"org.opspilot.source-tree": source["tree_sha256"]}
                },
            }
        ]
        scan = {
            "ArtifactType": "container_image",
            "Metadata": {"ImageID": image_id},
            "Results": [{"Target": "synthetic", "Vulnerabilities": [], "Secrets": []}],
        }
        sbom = {
            "spdxVersion": "SPDX-2.3",
            "SPDXID": "SPDXRef-DOCUMENT",
            "packages": [
                {
                    "SPDXID": "SPDXRef-fixture",
                    "name": image_id,
                    "primaryPackagePurpose": "CONTAINER",
                    "annotations": [{"comment": "ImageID: " + image_id}],
                }
            ],
            "relationships": [
                {
                    "spdxElementId": "SPDXRef-DOCUMENT",
                    "relatedSpdxElement": "SPDXRef-fixture",
                    "relationshipType": "DESCRIBES",
                }
            ],
        }
        database = {
            "Version": 2,
            "UpdatedAt": (NOW - timedelta(hours=2)).isoformat(),
            "DownloadedAt": (NOW - timedelta(hours=1)).isoformat(),
            "NextUpdate": (NOW + timedelta(hours=22)).isoformat(),
        }
        database_ref = write(output / f"{name}-database.json", database)
        scan_ref = write(output / f"{name}-scan.json", scan)
        sbom_ref = write(output / f"{name}-sbom.json", sbom)
        provenance = {
            "kind": "opspilot-local-build-v1",
            "image_id": image_id,
            "platform": "linux/amd64",
            "source": source,
            "built_at": (NOW - timedelta(minutes=1)).isoformat(),
            "database_sha256": database_ref["sha256"],
            "scanner_sha256": sorted(SCANNER_HASHES)[0],
            "scan_sha256": scan_ref["sha256"],
            "sbom_sha256": sbom_ref["sha256"],
        }
        bundle["images"][name] = {
            "platform": "linux/amd64",
            "image_id": image_id,
            "manifest_digest": None,
            "inspect": write(output / f"{name}-inspect.json", inspect),
            "scan": {
                **scan_ref,
                "exit_code": 0,
                "scanner": "trivy",
                "version": "0.76.1",
                "binary_sha256": sorted(SCANNER_HASHES)[0],
                "created_at": NOW.isoformat(),
            },
            "database": database_ref,
            "sbom": sbom_ref,
            "provenance": write(output / f"{name}-provenance.json", provenance),
        }
    write(output / "bundle.json", bundle)
    return root, output, bundle


def check(
    candidate: tuple[Path, Path, dict[str, Any]], mode: str = "local"
) -> dict[str, Any]:
    root, output, bundle = candidate
    write(output / "bundle.json", bundle)
    return validate_bundle(output / "bundle.json", root=root, now=NOW, mode=mode)


def rewrite_bound(
    candidate: tuple[Path, Path, dict[str, Any]], key: str, data: Any
) -> None:
    _, output, bundle = candidate
    item = bundle["images"]["api"]
    old = item[key]
    item[key] = {**old, **write(output / old["path"], data)}
    if key in {"scan", "sbom", "database"}:
        provenance = read_json(output / item["provenance"]["path"])
        provenance[key + "_sha256"] = item[key]["sha256"]
        item["provenance"] = write(output / item["provenance"]["path"], provenance)


def test_local_integrity_never_authorizes_a_release(candidate: Any) -> None:
    result = check(candidate)
    assert result["status"] == "local_evidence_consistent"
    assert result["release_authorized"] is False
    assert result["source_status"] == "clean_commit"


def test_self_authored_approval_boolean_cannot_open_promotion(candidate: Any) -> None:
    candidate[2]["human_approved"] = True
    candidate[2]["github_checks_passed"] = True
    for item in candidate[2]["images"].values():
        item["manifest_digest"] = "sha256:" + "a" * 64
    result = check(candidate, "promotion")
    assert result["status"] == "blocked"
    assert (
        "fresh_github_review_and_environment_verification_not_implemented"
        in result["blockers"]
    )
    assert result["release_authorized"] is False


@pytest.mark.parametrize("severity", ["HIGH", "CRITICAL"])
def test_real_scan_severity_blocks_each_candidate(
    candidate: Any, severity: str
) -> None:
    _, output, bundle = candidate
    scan = read_json(output / bundle["images"]["api"]["scan"]["path"])
    scan["Results"][0]["Vulnerabilities"] = [
        {"VulnerabilityID": "CVE-fixture", "Severity": severity}
    ]
    rewrite_bound(candidate, "scan", scan)
    result = check(candidate)
    assert result["status"] == "blocked"
    assert result["images"]["api"]["findings"][severity] == 1


def test_secret_blocks_even_when_vulnerabilities_are_empty(candidate: Any) -> None:
    _, output, bundle = candidate
    scan = read_json(output / bundle["images"]["api"]["scan"]["path"])
    scan["Results"][0]["Secrets"] = [{"RuleID": "synthetic-rule"}]
    rewrite_bound(candidate, "scan", scan)
    assert "api:security_findings" in check(candidate)["blockers"]


@pytest.mark.parametrize(
    "mutation,code",
    [
        (lambda b: b.update(platform="linux/arm64"), "wrong_platform"),
        (lambda b: b["images"].pop("builder"), "incomplete_image_set"),
        (
            lambda b: b["images"]["api"].update(platform="linux/arm64"),
            "wrong_image_platform",
        ),
        (
            lambda b: b["images"]["api"]["scan"].update(exit_code=1),
            "scanner_failed_or_unpinned",
        ),
        (
            lambda b: b["images"]["api"]["scan"].update(exit_code=False),
            "scanner_failed_or_unpinned",
        ),
        (
            lambda b: b["images"]["api"]["scan"].update(version="latest"),
            "scanner_failed_or_unpinned",
        ),
        (
            lambda b: b["images"]["api"]["scan"].update(
                created_at="2026-10-27T00:00:00Z"
            ),
            "stale_evidence",
        ),
        (
            lambda b: b["images"]["api"]["scan"].update(sha256="f" * 64),
            "artifact_hash_mismatch",
        ),
        (
            lambda b: b["images"]["api"]["scan"].update(path="../outside.json"),
            "unsafe_artifact_path",
        ),
        (
            lambda b: b["source"].update(commit="b" * 40),
            "source_drift_or_unbound_commit",
        ),
    ],
)
def test_tampered_metadata_rejected(candidate: Any, mutation: Any, code: str) -> None:
    mutation(candidate[2])
    with pytest.raises(EvidenceError, match=code):
        check(candidate)


@pytest.mark.parametrize(
    "mutation,code",
    [
        (
            lambda x: x[0].update(Architecture="arm64"),
            "inspect_identity_or_platform_mismatch",
        ),
        (
            lambda x: x[0].update(Id="sha256:" + "f" * 64),
            "inspect_identity_or_platform_mismatch",
        ),
        (
            lambda x: x[0]["Config"]["Labels"].update(
                {"org.opspilot.source-tree": "0" * 64}
            ),
            "image_source_label_mismatch",
        ),
    ],
)
def test_rehashed_inspect_cannot_misbind_platform_or_source(
    candidate: Any, mutation: Any, code: str
) -> None:
    _, output, bundle = candidate
    inspect = read_json(output / bundle["images"]["api"]["inspect"]["path"])
    mutation(inspect)
    rewrite_bound(candidate, "inspect", inspect)
    with pytest.raises(EvidenceError, match=code):
        check(candidate)


@pytest.mark.parametrize(
    "mutation,code",
    [
        (
            lambda x: x["Metadata"].update(ImageID="sha256:" + "f" * 64),
            "scan_subject_or_results_mismatch",
        ),
        (lambda x: x.update(Results=[]), "scan_subject_or_results_mismatch"),
        (
            lambda x: x["Results"][0].update(Vulnerabilities=[{}]),
            "missing_vulnerability_severity",
        ),
    ],
)
def test_rehashed_scan_still_requires_real_subject_and_results(
    candidate: Any, mutation: Any, code: str
) -> None:
    _, output, bundle = candidate
    scan = read_json(output / bundle["images"]["api"]["scan"]["path"])
    mutation(scan)
    rewrite_bound(candidate, "scan", scan)
    with pytest.raises(EvidenceError, match=code):
        check(candidate)


def test_source_change_or_new_untracked_source_invalidates_evidence(
    candidate: Any,
) -> None:
    root, _, _ = candidate
    (root / "new.py").write_text("print('changed')\n")
    with pytest.raises(EvidenceError, match="source_drift"):
        check(candidate)


def test_working_tree_snapshot_is_not_bound_to_head(candidate: Any) -> None:
    root, _, _ = candidate
    (root / "app.py").write_text("print('new bytes')\n")
    source = source_snapshot(root)
    assert source["status"] == "working_tree"
    assert source["commit"] is None
    assert source["base_commit"] is not None
    assert source["tree_sha256"] == canonical_hash(source["files"])


def test_untrusted_artifact_symlink_is_rejected(candidate: Any) -> None:
    _, output, bundle = candidate
    reference = bundle["images"]["api"]["scan"]
    scan = output / reference["path"]
    actual = output / "retained.json"
    scan.rename(actual)
    scan.symlink_to(actual)
    with pytest.raises(EvidenceError, match="symlink_artifact"):
        artifact(output, reference)


def test_duplicate_keys_are_never_last_write_wins(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.json"
    path.write_text('{"status":"fail","status":"pass"}')
    with pytest.raises(EvidenceError, match="duplicate_json_key"):
        read_json(path)


def test_stale_provenance_and_scan_before_build_are_rejected(candidate: Any) -> None:
    _, output, bundle = candidate
    p = read_json(output / bundle["images"]["api"]["provenance"]["path"])
    p["built_at"] = (NOW + timedelta(minutes=1)).isoformat()
    rewrite_bound(candidate, "provenance", p)
    with pytest.raises(EvidenceError, match="scan_predates_build"):
        check(candidate)


def test_rehashed_sbom_for_another_image_is_not_accepted(candidate: Any) -> None:
    _, output, bundle = candidate
    sbom = read_json(output / bundle["images"]["api"]["sbom"]["path"])
    sbom["packages"][0]["name"] = "sha256:" + "f" * 64
    rewrite_bound(candidate, "sbom", sbom)
    with pytest.raises(EvidenceError, match="sbom_subject_mismatch"):
        check(candidate)


@pytest.mark.parametrize(
    "field,value",
    [
        ("UpdatedAt", (NOW - timedelta(days=3)).isoformat()),
        ("NextUpdate", (NOW - timedelta(seconds=1)).isoformat()),
        ("Version", True),
    ],
)
def test_fresh_scan_cannot_hide_stale_database(
    candidate: Any, field: str, value: Any
) -> None:
    _, output, bundle = candidate
    db = read_json(output / bundle["images"]["api"]["database"]["path"])
    db[field] = value
    rewrite_bound(candidate, "database", db)
    with pytest.raises(EvidenceError):
        check(candidate)


def test_forged_scanner_version_does_not_replace_binary_checksum(
    candidate: Any,
) -> None:
    candidate[2]["images"]["api"]["scan"]["binary_sha256"] = "0" * 64
    with pytest.raises(EvidenceError, match="scanner_failed_or_unpinned"):
        check(candidate)


def test_build_context_excludes_gitignored_files(candidate: Any) -> None:
    from scripts.release_build import stage_source_context

    root, output, _ = candidate
    (root / ".gitignore").write_text("*.tmp\n")
    (root / "backend/app").mkdir(parents=True)
    (root / "backend/app/private.tmp").write_text("must not enter image")
    (root / "backend/app/visible.py").write_text("print('included')\n")
    source = source_snapshot(root)
    assert "backend/app/private.tmp" not in source["files"]
    context = stage_source_context(root, output / "context", source["files"])
    assert not (context / "backend/app/private.tmp").exists()
    assert (context / "backend/app/visible.py").read_text() == "print('included')\n"
    assert {
        str(path.relative_to(context)): sha256(path.read_bytes())
        for path in context.rglob("*")
        if path.is_file()
    } == source["files"]


def test_changed_source_is_rejected_before_context_can_build(candidate: Any) -> None:
    from scripts.release_build import stage_source_context

    root, output, bundle = candidate
    (root / "app.py").write_text("print('different')\n")
    with pytest.raises(ValueError, match="changed before build-context"):
        stage_source_context(root, output / "context", bundle["source"]["files"])


def test_symlink_source_is_rejected_during_context_capture(candidate: Any) -> None:
    from scripts.release_build import stage_source_context

    root, output, bundle = candidate
    original = root / "app.py"
    renamed = root / "another.py"
    original.rename(renamed)
    original.symlink_to(renamed)
    with pytest.raises(EvidenceError, match="symlink"):
        stage_source_context(root, output / "context", bundle["source"]["files"])


def test_context_is_fresh_and_frozen_dockerfile_is_used(candidate: Any) -> None:
    from scripts.release_build import build_arguments, stage_source_context

    root, output, _ = candidate
    (root / "backend").mkdir()
    (root / "backend/Dockerfile").write_text("FROM scratch\n")
    source = source_snapshot(root)
    context = stage_source_context(root, output / "context", source["files"])
    with pytest.raises(FileExistsError):
        stage_source_context(root, context, source["files"])
    arguments = build_arguments(
        "unix:///var/run/docker.sock",
        context,
        "backend/Dockerfile",
        "opspilot-test:synthetic",
        source["tree_sha256"],
        "builder",
    )
    assert arguments[3:5] == ["buildx", "build"]
    assert arguments[arguments.index("--builder") + 1] == "default"
    assert arguments[arguments.index("--platform") + 1] == "linux/amd64"
    assert "--load" in arguments
    assert arguments[arguments.index("-f") + 1] == str(context / "backend/Dockerfile")
    assert arguments[-1] == str(context)
    assert "." not in arguments


def test_build_environment_cannot_redirect_builder_or_inherit_registry_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import release_build

    for key in (
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_CONFIG",
        "DOCKER_AUTH_CONFIG",
        "DOCKER_BUILDKIT",
        "BUILDX_BUILDER",
        "BUILDKIT_HOST",
        "AWS_PROFILE",
        "GITHUB_TOKEN",
        "GH_TOKEN",
    ):
        monkeypatch.setenv(key, "untrusted")
    plugin_directory = tmp_path / "trusted-desktop-plugins"
    plugin_directory.mkdir()
    monkeypatch.setattr(release_build, "DOCKER_DESKTOP_PLUGINS", plugin_directory)
    import platform

    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    environment = release_build.build_environment(tmp_path, "unix:///verified.sock")
    assert environment["DOCKER_HOST"] == "unix:///verified.sock"
    assert environment["DOCKER_BUILDKIT"] == "1"
    assert (
        "DOCKER_CONTEXT" not in environment and "DOCKER_AUTH_CONFIG" not in environment
    )
    assert "BUILDX_BUILDER" not in environment and "BUILDKIT_HOST" not in environment
    assert "AWS_PROFILE" not in environment and "GITHUB_TOKEN" not in environment
    config = json.loads((tmp_path / "docker-config/config.json").read_text())
    assert config == {"auths": {}, "cliPluginsExtraDirs": [str(plugin_directory)]}


def test_context_mutation_during_build_is_rejected(candidate: Any) -> None:
    from scripts.release_build import stage_source_context, verify_source_context

    root, output, bundle = candidate
    files = bundle["source"]["files"]
    context = stage_source_context(root, output / "context", files)
    (context / "app.py").write_text("unexpected build input")
    with pytest.raises(ValueError, match="build-context verification"):
        verify_source_context(context, files)
