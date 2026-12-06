"""Install the reviewed Terraform binary inside this project, never globally."""

import argparse
import hashlib
import json
import platform
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from scripts.setup_container_tools import verified_bytes

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.16.5"
ARCHIVE_SHA256 = (
    "sha256:ecdef65e24193d627f27c39baeda31295f08c938d8a3d4764f442fb916d4b7dc"
)
BINARY_SHA256 = (
    "sha256:22df21d6313d216a8c43737fc8c07411dd744925059f946e86d60cbad1acea23"
)
URL = (
    "https://releases.hashicorp.com/terraform/1.16.5/terraform_1.16.5_darwin_arm64.zip"
)
TARGET = ROOT / "qa/n21-tools/bin/terraform"

LINUX_ARCHIVE_SHA256 = (
    "sha256:2bc2fcfff033265c9e02ca0351f01794eb122f62a9b2a49a3294b9e49eaab5e4"
)
LINUX_BINARY_SHA256 = (
    "sha256:2807bc0c4edde23aabe665a82482398e0b67c537bcf556669a9b0e9580c4f510"
)
LINUX_URL = (
    "https://releases.hashicorp.com/terraform/1.16.5/terraform_1.16.5_linux_amd64.zip"
)


@dataclass(frozen=True)
class TerraformPin:
    platform: str
    url: str
    archive_sha256: str
    binary_sha256: str


def pin_for_platform(system: str, machine: str) -> TerraformPin:
    if (system, machine) == ("Darwin", "arm64"):
        return TerraformPin("darwin_arm64", URL, ARCHIVE_SHA256, BINARY_SHA256)
    if system == "Linux" and machine in {"x86_64", "amd64"}:
        return TerraformPin(
            "linux_amd64", LINUX_URL, LINUX_ARCHIVE_SHA256, LINUX_BINARY_SHA256
        )
    raise ValueError(
        "Only reviewed macOS arm64 and Linux amd64 tool pins are supported"
    )


def install(*, check_only: bool) -> dict[str, str]:
    pin = pin_for_platform(platform.system(), platform.machine())
    if any(path.is_symlink() for path in (TARGET, *TARGET.parents)):
        raise ValueError("Tool paths must not contain symbolic links")
    if TARGET.exists():
        verified_bytes(TARGET, pin.binary_sha256)
    elif check_only:
        raise ValueError("Project Terraform is missing; run setup first")
    else:
        TARGET.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TARGET.parent) as temporary:
            archive = Path(temporary) / "terraform.zip"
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
                    "120",
                    pin.url,
                    "--output",
                    str(archive),
                ],
                check=True,
                timeout=130,
            )
            verified_bytes(archive, pin.archive_sha256)
            with zipfile.ZipFile(archive) as bundle:
                entry = bundle.getinfo("terraform")
                if entry.file_size > 268_435_456 or entry.is_dir():
                    raise ValueError("Invalid Terraform archive member")
                binary = bundle.read(entry)
            if "sha256:" + hashlib.sha256(binary).hexdigest() != pin.binary_sha256:
                raise ValueError("Terraform binary checksum mismatch")
            staged = Path(temporary) / "terraform"
            staged.write_bytes(binary)
            staged.chmod(0o700)
            staged.replace(TARGET)
    # No AWS credentials or CLI overrides are passed to the version command.
    result = subprocess.run(
        [str(TARGET), "version", "-json"],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
        env={"CHECKPOINT_DISABLE": "1"},
    )
    observed = json.loads(result.stdout)
    if (
        observed.get("terraform_version") != VERSION
        or observed.get("platform") != pin.platform
    ):
        raise ValueError("Unexpected Terraform version or platform")
    return {
        "version": VERSION,
        "platform": pin.platform,
        "binary_sha256": pin.binary_sha256,
        "path": str(TARGET),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(install(check_only=args.check_only), indent=2))


if __name__ == "__main__":
    main()
