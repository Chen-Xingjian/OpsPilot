"""Build and inspect fresh local amd64 candidates; never publish or deploy."""

import argparse
import json
import os
import platform
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.release_gate import (
    PLATFORM,
    safe_file,
    sha256,
    source_snapshot,
    validate_bundle,
)
from scripts.sprint1_regression import execute

ROOT = Path(__file__).resolve().parents[1]
DOCKER_DESKTOP_PLUGINS = Path("/Applications/Docker.app/Contents/Resources/cli-plugins")


def write(path: Path, value: object) -> None:
    with path.open("x") as stream:
        stream.write(json.dumps(value, indent=2, sort_keys=True) + "\n")


def reference(path: Path, directory: Path) -> dict[str, str]:
    return {
        "path": str(path.relative_to(directory)),
        "sha256": sha256(path.read_bytes()),
    }


def stage_source_context(root: Path, context: Path, files: dict[str, str]) -> Path:
    """Copy only frozen publication inputs, never the live/ignored working tree."""
    if not files or any(path.is_symlink() for path in (context, *context.parents)):
        raise ValueError("A fresh regular frozen build context is required")
    context.mkdir(mode=0o700)
    for name, expected in sorted(files.items()):
        original = safe_file(root, name)
        content = original.read_bytes()
        if sha256(content) != expected:
            raise ValueError("Source changed before build-context capture")
        destination = context / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as stream:
            stream.write(content)
        # Preserve only ordinary executable/read bits, never special mode bits.
        destination.chmod(original.stat().st_mode & 0o777)
    verify_source_context(context, files)
    return context


def verify_source_context(context: Path, files: dict[str, str]) -> None:
    actual = {
        str(path.relative_to(context)): sha256(
            safe_file(context, str(path.relative_to(context))).read_bytes()
        )
        for path in context.rglob("*")
        if path.is_file() or path.is_symlink()
    }
    if actual != files:
        raise ValueError("Frozen build-context verification failed")


def build_environment(output: Path, endpoint: str) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(
            (
                "AWS_",
                "OPSPILOT_",
                "TRIVY_",
                "TF_",
                "GITHUB_",
                "ACTIONS_",
                "DOCKER_",
                "BUILDX_",
                "BUILDKIT_",
            )
        )
        and key not in {"GH_TOKEN", "GITHUB_TOKEN"}
    }
    environment["DOCKER_HOST"] = endpoint
    environment["DOCKER_BUILDKIT"] = "1"
    docker_config = output / "docker-config"
    docker_config.mkdir()
    document: dict[str, Any] = {"auths": {}}
    if platform.system() == "Darwin" and DOCKER_DESKTOP_PLUGINS.is_dir():
        document["cliPluginsExtraDirs"] = [str(DOCKER_DESKTOP_PLUGINS)]
    (docker_config / "config.json").write_text(json.dumps(document) + "\n")
    environment["DOCKER_CONFIG"] = str(docker_config)
    environment["TRIVY_CACHE_DIR"] = str(ROOT / "qa/n22-trivy-cache")
    return environment


def build_arguments(
    endpoint: str,
    context: Path,
    dockerfile: str,
    tag: str,
    source_digest: str,
    target: str | None,
) -> list[str]:
    arguments = [
        "docker",
        "--host",
        endpoint,
        "buildx",
        "build",
        "--builder",
        "default",
        "--load",
        "--platform",
        PLATFORM,
        "--label",
        "org.opspilot.source-tree=" + source_digest,
        "-f",
        str(safe_file(context, dockerfile)),
        "-t",
        tag,
    ]
    if target is not None:
        arguments += ["--target", target]
    return [*arguments, str(context)]


def build(output: Path, trivy: Path) -> dict[str, Any]:
    from scripts.setup_container_tools import tools_for_platform, verified_bytes

    from app.db.local import LocalDocker

    if output.parent != ROOT / "qa" or not output.name.startswith("n22-release-"):
        raise ValueError("Use a fresh immediate qa/n22-release-* directory")
    if output.exists() or any(p.is_symlink() for p in (output, *output.parents)):
        raise ValueError("Output already exists or traverses a symlink")
    if not trivy.is_file() or trivy.is_symlink():
        raise ValueError("A regular pinned Trivy binary is required")
    tool = next(
        t
        for t in tools_for_platform(platform.system(), platform.machine())
        if t.name == "trivy"
    )
    scanner_sha256 = sha256(verified_bytes(trivy, tool.binary_sha256))
    version = subprocess.check_output([str(trivy), "--version"], text=True, timeout=10)
    if version.splitlines()[0] != "Version: 0.76.1":
        raise ValueError("Trivy 0.76.1 is required")
    docker = LocalDocker.resolve()
    source = source_snapshot(ROOT)
    output.mkdir(parents=False)
    write(output / "source.json", source)
    (output / "trivy.yaml").write_text("{}\n")
    (output / "empty.ignore").write_text("")
    environment = build_environment(output, docker.endpoint)
    identifier = uuid.uuid4().hex
    bundle: dict[str, Any] = {
        "schema_version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "source": source,
        "platform": PLATFORM,
        "images": {},
    }
    counter = 0

    def command(arguments: list[str], name: str, timeout: int = 600) -> dict[str, Any]:
        nonlocal counter
        counter += 1
        record = execute(
            arguments,
            cwd=ROOT,
            environment=environment,
            output=output,
            name=f"{counter:02}-{name}",
            timeout=timeout,
        )
        if (
            record["returncode"] != 0
            or record["timed_out"]
            or record["output_truncated"]
            or record["group_signal_error"]
        ):
            raise ValueError("Command failed; original output retained")
        return record

    try:
        context = stage_source_context(ROOT, output / "context", source["files"])
        command(
            ["docker", "--host", docker.endpoint, "buildx", "version"],
            "buildx-version",
            30,
        )
        for name, dockerfile, target in (
            ("api", "backend/Dockerfile", None),
            ("web", "frontend/Dockerfile", None),
            ("builder", "frontend/Dockerfile", "builder"),
        ):
            print(f"Building and scanning {name} for {PLATFORM}.", flush=True)
            tag = f"opspilot-n22-{name}:{identifier}"
            arguments = build_arguments(
                docker.endpoint,
                context,
                dockerfile,
                tag,
                source["tree_sha256"],
                target,
            )
            verify_source_context(context, source["files"])
            command(arguments, name + "-build", 1200)
            verify_source_context(context, source["files"])
            built_at = datetime.now(UTC).isoformat()
            inspect_record = command(
                ["docker", "--host", docker.endpoint, "image", "inspect", tag],
                name + "-inspect",
                30,
            )
            inspect = json.loads((output / inspect_record["log"]).read_text())
            image_id = inspect[0]["Id"]
            inspect_path = output / f"{name}-inspect.json"
            write(inspect_path, inspect)
            scan_path, sbom_path = (
                output / f"{name}-scan.json",
                output / f"{name}-sbom.json",
            )
            command(
                [
                    str(trivy),
                    "image",
                    "--config",
                    str(output / "trivy.yaml"),
                    "--ignorefile",
                    str(output / "empty.ignore"),
                    "--image-src",
                    "docker",
                    "--scanners",
                    "vuln,secret",
                    "--format",
                    "json",
                    "--output",
                    str(scan_path),
                    "--exit-code",
                    "0",
                    image_id,
                ],
                name + "-scan",
                600,
            )
            scanned_at = datetime.now(UTC).isoformat()
            database_path = output / f"{name}-database.json"
            database_metadata = json.loads(
                (ROOT / "qa/n22-trivy-cache/db/metadata.json").read_text()
            )
            write(database_path, database_metadata)
            command(
                [
                    str(trivy),
                    "image",
                    "--config",
                    str(output / "trivy.yaml"),
                    "--ignorefile",
                    str(output / "empty.ignore"),
                    "--image-src",
                    "docker",
                    "--format",
                    "spdx-json",
                    "--output",
                    str(sbom_path),
                    image_id,
                ],
                name + "-sbom",
                600,
            )
            receipt = {
                "kind": "opspilot-local-build-v1",
                "source": source,
                "image_id": image_id,
                "platform": PLATFORM,
                "built_at": built_at,
                "database_sha256": sha256(database_path.read_bytes()),
                "scanner_sha256": scanner_sha256,
                "scan_sha256": sha256(scan_path.read_bytes()),
                "sbom_sha256": sha256(sbom_path.read_bytes()),
                "trust": (
                    "Self-authored local execution record; "
                    "not a signed remote attestation"
                ),
            }
            provenance_path = output / f"{name}-provenance.json"
            write(provenance_path, receipt)
            bundle["images"][name] = {
                "image_id": image_id,
                "local_tag": tag,
                "manifest_digest": None,
                "platform": PLATFORM,
                "inspect": reference(inspect_path, output),
                "scan": {
                    **reference(scan_path, output),
                    "exit_code": 0,
                    "scanner": "trivy",
                    "version": "0.76.1",
                    "binary_sha256": scanner_sha256,
                    "created_at": scanned_at,
                },
                "database": reference(database_path, output),
                "sbom": reference(sbom_path, output),
                "provenance": reference(provenance_path, output),
            }
        verify_source_context(context, source["files"])
        if source_snapshot(ROOT) != source:
            raise ValueError("Source changed during build; rebuild a new candidate")
        write(output / "bundle.json", bundle)
        result = validate_bundle(output / "bundle.json", root=ROOT)
        write(output / "summary.json", result)
        return result
    except BaseException as error:
        write(
            output / "failure.json",
            {
                "status": "invalid",
                "type": type(error).__name__,
                "completed_images": sorted(bundle["images"]),
                "release_authorized": False,
                "note": (
                    "Inspect retained command records; "
                    "no publication or deployment occurred"
                ),
            },
        )
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--trivy", type=Path, default=ROOT / "qa/n20-tools/bin/trivy")
    args = parser.parse_args()
    try:
        result = build(args.output.absolute(), args.trivy.absolute())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        print("Candidate preparation failed; retained output is not release approval.")
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 3 if result["status"] == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
