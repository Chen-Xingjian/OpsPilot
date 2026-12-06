"""Install checksum-pinned container CI tools into the project directory."""

import argparse
import hashlib
import json
import platform
import subprocess
import tarfile
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
DESTINATION = ROOT / "qa/n20-tools/bin"


@dataclass(frozen=True)
class Tool:
    name: str
    url: str
    archive_sha256: str
    binary_sha256: str
    member: str | None
    version_args: tuple[str, ...]


TOOLS = (
    Tool(
        "kind",
        "https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-darwin-arm64",
        "sha256:0c8c7dbe5e23594a198b786c4bc13dacc101fa6196b0cb0b23a1ca44e61f4b4f",
        "sha256:0c8c7dbe5e23594a198b786c4bc13dacc101fa6196b0cb0b23a1ca44e61f4b4f",
        None,
        ("version",),
    ),
    Tool(
        "helm",
        "https://get.helm.sh/helm-v4.3.0-darwin-arm64.tar.gz",
        "sha256:d3870437e1e95b67f8edbde964156c84a26503f560821d40c542441658934fba",
        "sha256:ed7defb5950888de567b2ba32f6795efbba172227aba7dfd2ee110549194f5c4",
        "darwin-arm64/helm",
        ("version", "--short"),
    ),
    Tool(
        "trivy",
        "https://github.com/aquasecurity/trivy/releases/download/v0.76.1/trivy_0.76.1_macOS-ARM64.tar.gz",
        "sha256:11a9b6cd2752011b54f01ea4bd0dbfa9f0c41dc6538d5a3f9d23955f471bf4e5",
        "sha256:5c03401caf9d3cc04d9e0c7f3abd102e97518e8237465cce702162b605535e8d",
        "trivy",
        ("--version",),
    ),
)


LINUX_AMD64_TOOLS = (
    Tool(
        "helm",
        "https://get.helm.sh/helm-v4.3.0-linux-amd64.tar.gz",
        "sha256:86584a54def73570558f66f5111cc53dfed56689637ae32c1201205d494f54fb",
        "sha256:57ce7fc4ea77b28ee6fa91ae071abcade74d3f524e80c9decff5877a5ac8eda4",
        "linux-amd64/helm",
        ("version", "--short"),
    ),
    Tool(
        "kind",
        "https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64",
        "sha256:aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d",
        "sha256:aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d",
        None,
        ("version",),
    ),
    Tool(
        "trivy",
        "https://github.com/aquasecurity/trivy/releases/download/v0.76.1/trivy_0.76.1_Linux-64bit.tar.gz",
        "sha256:c7cbe3137fb8a48a17574bede3dd6beb16742d1e9772929940fc90082c39d9c0",
        "sha256:d1dfca6ae10a1ad4540bb94e64f0510077c47008920a9b554986b39dca573d83",
        "trivy",
        ("--version",),
    ),
)


def tools_for_platform(system: str, machine: str) -> tuple[Tool, ...]:
    profiles = {("Darwin", "arm64"): TOOLS, ("Linux", "x86_64"): LINUX_AMD64_TOOLS}
    try:
        return profiles[(system, machine)]
    except KeyError:
        raise ValueError(
            "No checksum-verified tool profile for this platform"
        ) from None


def verified_bytes(path: Path, expected: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("A regular owned tool file is required")
    content = path.read_bytes()
    if "sha256:" + hashlib.sha256(content).hexdigest() != expected:
        raise ValueError("Tool checksum mismatch; existing bytes were preserved")
    return content


def unpack(archive: Path, member: str | None) -> bytes:
    if member is None:
        return archive.read_bytes()
    with tarfile.open(archive, "r:gz") as bundle:
        for item in bundle.getmembers():
            path = PurePosixPath(item.name)
            if (
                path.is_absolute()
                or ".." in path.parts
                or not (item.isfile() or item.isdir())
            ):
                raise ValueError("Unsafe tool archive entry")
        selected = bundle.getmember(member)
        if not selected.isfile() or selected.size > 268_435_456:
            raise ValueError("Invalid tool binary")
        source = bundle.extractfile(selected)
        if source is None:
            raise ValueError("Missing tool binary")
        return source.read()


def install(tool: Tool, *, check_only: bool) -> dict[str, object]:
    target = DESTINATION / tool.name
    if target.exists() or target.is_symlink():
        verified_bytes(target, tool.binary_sha256)
    elif check_only:
        raise ValueError(f"Missing project-local tool: {tool.name}")
    else:
        if any(path.is_symlink() for path in (DESTINATION, *DESTINATION.parents)):
            raise ValueError("Tool destination must not contain symlinks")
        DESTINATION.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="download-", dir=DESTINATION.parent
        ) as staging:
            archive = Path(staging) / "archive"
            subprocess.run(
                [
                    "/usr/bin/curl",
                    "--fail",
                    "--silent",
                    "--show-error",
                    "--location",
                    "--proto",
                    "=https",
                    "--connect-timeout",
                    "15",
                    "--max-time",
                    "180",
                    "--max-filesize",
                    "268435456",
                    "--output",
                    str(archive),
                    tool.url,
                ],
                check=True,
                timeout=190,
            )
            verified_bytes(archive, tool.archive_sha256)
            content = unpack(archive, tool.member)
            if "sha256:" + hashlib.sha256(content).hexdigest() != tool.binary_sha256:
                raise ValueError("Extracted binary checksum mismatch")
            with target.open("xb") as output:
                output.write(content)
            target.chmod(0o755)
    result = subprocess.run(
        [str(target), *tool.version_args],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    return {**asdict(tool), "path": str(target), "version": result.stdout.strip()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    try:
        selected = tools_for_platform(platform.system(), platform.machine())
    except ValueError as error:
        raise SystemExit(str(error)) from None
    print(
        json.dumps(
            [install(tool, check_only=args.check_only) for tool in selected], indent=2
        )
    )


if __name__ == "__main__":
    main()
