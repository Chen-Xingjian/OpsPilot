"""Validate exact local release evidence without treating it as remote approval."""

import argparse
import hashlib
import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from scripts.setup_container_tools import LINUX_AMD64_TOOLS, TOOLS

ROOT = Path(__file__).resolve().parents[1]
SHA = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
PLATFORM = "linux/amd64"
MAX_AGE = timedelta(hours=24)
SCANNER_HASHES = {
    tool.binary_sha256.removeprefix("sha256:")
    for tool in (*TOOLS, *LINUX_AMD64_TOOLS)
    if tool.name == "trivy"
}


class EvidenceError(ValueError):
    """Evidence is missing, inconsistent, stale or unsafe to interpret."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise EvidenceError(code)


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def canonical_hash(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        require(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def read_json(path: Path) -> Any:
    require(path.is_file() and not path.is_symlink(), "missing_regular_artifact")
    require(path.stat().st_size <= 128 * 1024 * 1024, "artifact_too_large")
    return json.loads(path.read_bytes(), object_pairs_hook=unique_object)


def safe_file(root: Path, name: str) -> Path:
    relative = PurePosixPath(name)
    require(
        isinstance(name, str)
        and bool(name)
        and not relative.is_absolute()
        and ".." not in relative.parts
        and str(relative) == name,
        "unsafe_artifact_path",
    )
    path = root / name
    require(path.resolve().is_relative_to(root.resolve()), "artifact_outside_root")
    require(
        not any(p.is_symlink() for p in (path, *path.parents) if p != root.parent),
        "symlink_artifact",
    )
    require(path.is_file(), "missing_artifact")
    return path


def source_snapshot(root: Path) -> dict[str, Any]:
    names = (
        subprocess.check_output(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=root,
            timeout=15,
        )
        .decode()
        .rstrip("\0")
        .split("\0")
    )
    require(bool(names) and names != [""], "empty_source_inventory")
    files = {
        name: sha256(safe_file(root, name).read_bytes()) for name in sorted(set(names))
    }
    base = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True, timeout=15
    ).strip()
    require(COMMIT.fullmatch(base) is not None, "invalid_base_commit")
    dirty = bool(
        subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            cwd=root,
            timeout=15,
        ).strip()
    )
    return {
        "status": "working_tree" if dirty else "clean_commit",
        "base_commit": base,
        "commit": None if dirty else base,
        "files": files,
        "tree_sha256": canonical_hash(files),
    }


def timestamp(value: Any, now: datetime) -> datetime:
    require(isinstance(value, str), "missing_evidence_time")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise EvidenceError("invalid_evidence_time") from error
    require(parsed.tzinfo is not None, "unqualified_evidence_time")
    require(now - MAX_AGE <= parsed <= now + timedelta(minutes=5), "stale_evidence")
    return parsed


def artifact(root: Path, record: Any) -> Any:
    require(isinstance(record, dict), "invalid_artifact_record")
    name, expected = record.get("path"), record.get("sha256")
    require(isinstance(name, str), "invalid_artifact_path")
    require(
        isinstance(expected, str) and SHA.fullmatch(expected) is not None,
        "invalid_artifact_hash",
    )
    path = safe_file(root, name)
    require(sha256(path.read_bytes()) == expected, "artifact_hash_mismatch")
    return read_json(path)


def validate_sbom_subject(sbom: Any, image_id: str) -> None:
    require(isinstance(sbom, dict), "missing_software_inventory")
    packages, relationships = sbom.get("packages"), sbom.get("relationships")
    require(
        sbom.get("spdxVersion") in {"SPDX-2.2", "SPDX-2.3"}
        and isinstance(packages, list)
        and bool(packages)
        and isinstance(relationships, list),
        "missing_software_inventory",
    )
    containers = [
        p
        for p in packages
        if isinstance(p, dict) and p.get("primaryPackagePurpose") == "CONTAINER"
    ]
    require(len(containers) == 1, "ambiguous_sbom_subject")
    subject = containers[0]
    require(
        subject.get("name") == image_id
        and any(
            isinstance(a, dict) and a.get("comment") == "ImageID: " + image_id
            for a in subject.get("annotations", [])
        )
        and any(
            isinstance(rel, dict)
            and rel.get("spdxElementId") == sbom.get("SPDXID")
            and rel.get("relationshipType") == "DESCRIBES"
            and rel.get("relatedSpdxElement") == subject.get("SPDXID")
            for rel in relationships
        ),
        "sbom_subject_mismatch",
    )


def validate_database(metadata: Any, scan_time: datetime) -> None:
    require(
        isinstance(metadata, dict)
        and type(metadata.get("Version")) is int
        and metadata["Version"] == 2,
        "invalid_vulnerability_database",
    )
    updated = timestamp(metadata.get("UpdatedAt"), scan_time)
    downloaded = timestamp(metadata.get("DownloadedAt"), scan_time)
    try:
        next_update = datetime.fromisoformat(
            metadata["NextUpdate"].replace("Z", "+00:00")
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise EvidenceError("invalid_database_expiry") from None
    require(
        next_update.tzinfo is not None
        and updated <= downloaded
        and next_update > scan_time,
        "expired_vulnerability_database",
    )


def validate_bundle(
    bundle_path: Path,
    *,
    root: Path,
    now: datetime | None = None,
    mode: str = "local",
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    require(mode in {"local", "promotion"}, "invalid_gate_mode")
    bundle = read_json(bundle_path)
    require(
        isinstance(bundle, dict) and bundle.get("schema_version") == 1,
        "unsupported_bundle",
    )
    require(bundle.get("platform") == PLATFORM, "wrong_platform")
    timestamp(bundle.get("created_at"), now)
    source = bundle.get("source")
    require(isinstance(source, dict), "missing_source")
    require(source == source_snapshot(root), "source_drift_or_unbound_commit")
    require(
        isinstance(source.get("files"), dict)
        and source.get("tree_sha256") == canonical_hash(source["files"]),
        "invalid_source_digest",
    )
    images = bundle.get("images")
    require(
        isinstance(images, dict) and set(images) == {"api", "web", "builder"},
        "incomplete_image_set",
    )
    blockers: list[str] = []
    observed: dict[str, Any] = {}
    for name, item in sorted(images.items()):
        require(isinstance(item, dict), "invalid_image_record")
        image_id = item.get("image_id")
        require(
            isinstance(image_id, str) and DIGEST.fullmatch(image_id) is not None,
            "invalid_image_id",
        )
        require(item.get("platform") == PLATFORM, "wrong_image_platform")
        inspect = artifact(bundle_path.parent, item.get("inspect"))
        require(isinstance(inspect, list) and len(inspect) == 1, "invalid_inspect")
        info = inspect[0]
        require(
            info.get("Id") == image_id
            and info.get("Os") == "linux"
            and info.get("Architecture") == "amd64",
            "inspect_identity_or_platform_mismatch",
        )
        require(
            info.get("Config", {}).get("Labels", {}).get("org.opspilot.source-tree")
            == source["tree_sha256"],
            "image_source_label_mismatch",
        )
        scan_record = item.get("scan")
        require(isinstance(scan_record, dict), "missing_scan")
        require(
            type(scan_record.get("exit_code")) is int
            and scan_record["exit_code"] == 0
            and scan_record.get("scanner") == "trivy"
            and scan_record.get("version") == "0.76.1"
            and scan_record.get("binary_sha256") in SCANNER_HASHES,
            "scanner_failed_or_unpinned",
        )
        scan_time = timestamp(scan_record.get("created_at"), now)
        validate_database(artifact(bundle_path.parent, item.get("database")), scan_time)
        scan = artifact(bundle_path.parent, scan_record)
        require(
            isinstance(scan, dict)
            and scan.get("ArtifactType") == "container_image"
            and scan.get("Metadata", {}).get("ImageID") == image_id
            and isinstance(scan.get("Results"), list)
            and bool(scan["Results"]),
            "scan_subject_or_results_mismatch",
        )
        findings: dict[str, int] = {"CRITICAL": 0, "HIGH": 0, "secrets": 0}
        for result in scan["Results"]:
            require(isinstance(result, dict), "malformed_scan_results")
            vulnerabilities = result.get("Vulnerabilities", []) or []
            secrets = result.get("Secrets", []) or []
            require(
                isinstance(vulnerabilities, list) and isinstance(secrets, list),
                "malformed_scan_findings",
            )
            for finding in vulnerabilities:
                require(
                    isinstance(finding, dict)
                    and isinstance(finding.get("Severity"), str),
                    "missing_vulnerability_severity",
                )
                severity = finding["Severity"]
                require(
                    severity in {"UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL"},
                    "unknown_severity",
                )
                if severity in {"HIGH", "CRITICAL"}:
                    findings[severity] += 1
            findings["secrets"] += len(secrets)
        sbom = artifact(bundle_path.parent, item.get("sbom"))
        validate_sbom_subject(sbom, image_id)
        provenance = artifact(bundle_path.parent, item.get("provenance"))
        require(
            isinstance(provenance, dict)
            and provenance.get("kind") == "opspilot-local-build-v1"
            and provenance.get("image_id") == image_id
            and provenance.get("platform") == PLATFORM
            and provenance.get("source") == source
            and provenance.get("database_sha256") == item["database"]["sha256"]
            and provenance.get("scanner_sha256") == scan_record["binary_sha256"]
            and provenance.get("scan_sha256") == scan_record["sha256"]
            and provenance.get("sbom_sha256") == item["sbom"]["sha256"],
            "provenance_binding_mismatch",
        )
        built = timestamp(provenance.get("built_at"), now)
        require(built <= scan_time, "scan_predates_build")
        manifest = item.get("manifest_digest")
        require(
            manifest is None
            or (isinstance(manifest, str) and DIGEST.fullmatch(manifest) is not None),
            "invalid_manifest_digest",
        )
        if any(findings.values()):
            blockers.append(f"{name}:security_findings")
        observed[name] = {
            "image_id": image_id,
            "findings": findings,
            "manifest_digest": manifest,
        }
    if mode == "promotion":
        if source["status"] != "clean_commit":
            blockers.append("source_not_bound_to_clean_commit")
        if any(item.get("manifest_digest") is None for item in images.values()):
            blockers.append("registry_manifest_evidence_missing")
        # Local self-authored receipts have integrity, not independent trust.
        # No JSON boolean or uploaded bundle can establish remote approval.
        blockers += [
            "trusted_remote_build_and_registry_verification_not_implemented",
            "fresh_github_review_and_environment_verification_not_implemented",
            "authorized_target_and_cloud_smoke_not_verified",
        ]
    return {
        "mode": mode,
        "status": "blocked" if blockers else "local_evidence_consistent",
        "blockers": blockers,
        "images": observed,
        "source_status": source["status"],
        "source_tree_sha256": source["tree_sha256"],
        "release_authorized": False,
        "scope": (
            "Local integrity and policy checks only; "
            "no remote trust or release approval"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--mode", choices=("local", "promotion"), default="local")
    args = parser.parse_args()
    try:
        result = validate_bundle(args.bundle, root=ROOT, mode=args.mode)
    except (
        EvidenceError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
    ):
        print(
            json.dumps(
                {
                    "status": "invalid",
                    "release_authorized": False,
                    "reason": "invalid_or_unavailable_evidence",
                }
            )
        )
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 3 if result["status"] == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
