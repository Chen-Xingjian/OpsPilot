"""Capture and verify a local proposal; never approve, publish or freeze a release."""

import argparse
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from scripts.release_gate import (
    COMMIT,
    EvidenceError,
    canonical_hash,
    read_json,
    require,
    safe_file,
    sha256,
)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "release/rc-manifest.json"
CRITERIA = "release/acceptance-criteria.json"
ANCHORS = (
    ".gitignore",
    ".python-version",
    ".node-version",
    ".uv-version",
    "pyproject.toml",
    "uv.lock",
    "frontend/package.json",
    "frontend/package-lock.json",
    "data/processed/n05/manifest.json",
    "data/retrieval/n13-model.json",
    "backend/app/answers/generation.py",
    "backend/app/retrieval/config.py",
    "backend/app/retrieval/hybrid.py",
    "evals/manifest.json",
    "evals/scoring.py",
    "evals/contracts.py",
    "docs/eval-protocol.md",
    "docs/security-regressions.md",
    CRITERIA,
)
LIMITATIONS = (
    "Content consistency is not authenticated provenance or an executed check.",
    "No human decision, image build, registry digest or cloud proof is supplied.",
    "No sealed content is read; validation and sealed execution remain separate.",
    "Model asset pins are recorded; installed model weights are not inspected.",
    "The exact manifest path is excluded to avoid a self-referential source hash.",
    "Snapshot scope: paths and bytes, not permissions or atomic filesystem views.",
    "Git status is informational; index flags never establish a release commit.",
)


# Explicit publication boundary, independent of changes to Git ignore rules.
PUBLIC_DOCUMENTS_AND_EVALUATION = frozenset(
    (
        "docs/DEVELOPMENT.md",
        "docs/REPOSITORY_LAYOUT.md",
        "docs/TECHNICAL_VERIFICATION.md",
        "docs/access-control.md",
        "docs/adr/0001-modular-monolith.md",
        "docs/adr/0002-durable-jobs-and-confirmed-effects.md",
        "docs/adr/0003-identity-data-and-cloud-boundaries.md",
        "docs/adr/0004-ai-integration-boundaries.md",
        "docs/agent-workflows.md",
        "docs/analytics.md",
        "docs/answers.md",
        "docs/architecture.md",
        "docs/architecture.png",
        "docs/authentication.md",
        "docs/cloud-candidate.md",
        "docs/cloud-deployment.md",
        "docs/cloud-infrastructure.md",
        "docs/cloud-plan.md",
        "docs/cloud-runtime.md",
        "docs/containers.md",
        "docs/data-dictionary.md",
        "docs/demo.md",
        "docs/eval-protocol.md",
        "docs/evaluation.md",
        "docs/local-slice.md",
        "docs/mcp-tools.md",
        "docs/migrations.md",
        "docs/mock-tickets.md",
        "docs/operations.md",
        "docs/performance-cost.md",
        "docs/portfolio-evidence.md",
        "docs/release.md",
        "docs/retrieval.md",
        "docs/runbooks/dependency-update.md",
        "docs/runbooks/incident.md",
        "docs/runbooks/restore.md",
        "docs/runbooks/rollback.md",
        "docs/security-regressions.md",
        "docs/sprint1-regressions.md",
        "docs/threat-model.md",
        "docs/workbench.md",
        "evals/__init__.py",
        "evals/aggregate_review.py",
        "evals/analysis.py",
        "evals/answers/n14-dev-v1.json",
        "evals/answers/n14-dev-v1.sha256",
        "evals/calibration-plan.json",
        "evals/calibration.py",
        "evals/contracts.py",
        "evals/dataset.py",
        "evals/dev/tasks.json",
        "evals/manifest.json",
        "evals/retrieval/n13-dev-v1.json",
        "evals/retrieval/n13-dev-v1.sha256",
        "evals/runner.py",
        "evals/runtime.py",
        "evals/scoring.py",
        "evals/validation/README.md",
    )
)


def public_name(name: str) -> None:
    """Reject sensitive paths before opening any discovered source content."""
    relative = PurePosixPath(name)
    require(
        bool(name)
        and str(relative) == name
        and not relative.is_absolute()
        and ".." not in relative.parts
        and "\\" not in name,
        "unsafe_source_path",
    )
    parts = relative.parts
    lower = tuple(part.lower() for part in parts)
    require(
        not set(lower).intersection(
            {"sealed", "gold", ".git", ".aws", ".agents", "node_modules", ".venv"}
        )
        and lower[0] not in {"qa", "research", "prompts", "templates"}
        and not name.lower().startswith(
            ("docs/evidence/", "docs/reports/", "evals/reports/")
        )
        and not (
            name.lower().startswith("evals/validation/")
            and name != "evals/validation/README.md"
        )
        and (
            name == ".env.example" or not any(part.startswith(".env") for part in lower)
        )
        and relative.suffix.lower()
        not in {".pem", ".key", ".tfstate", ".tfplan", ".tfvars"}
        and not relative.name.lower().endswith((".tfvars.json", ".tfstate.backup"))
        and name not in {"AGENTS.md", "HOW_TO_USE.md", "PACKAGE_MANIFEST.json"}
        and (
            lower[0] not in {"docs", "evals"} or name in PUBLIC_DOCUMENTS_AND_EVALUATION
        ),
        "private_source_path",
    )


def git(root: Path, arguments: list[str], *, input_bytes: bytes | None = None) -> bytes:
    result = subprocess.run(
        ["git", *arguments],
        cwd=root,
        input=input_bytes,
        capture_output=True,
        timeout=15,
        check=False,
    )
    require(result.returncode == 0, "git_inventory_failed")
    return result.stdout


def source(root: Path) -> dict[str, Any]:
    require(root.is_dir() and root.resolve() == root, "unsafe_source_root")
    top = git(root, ["rev-parse", "--show-toplevel"]).decode().strip()
    require(Path(top) == root, "source_root_is_not_repository_root")
    names = sorted(
        set(
            git(root, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"])
            .decode("utf-8")
            .rstrip("\0")
            .split("\0")
        )
    )
    require(bool(names) and names != [""], "empty_source_inventory")
    # Validate the entire inventory before reading even the first content file.
    for name in names:
        public_name(name)
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin", "-z"],
        input="\0".join(names).encode() + b"\0",
        cwd=root,
        capture_output=True,
        timeout=15,
        check=False,
    )
    require(ignored.returncode in {0, 1}, "git_ignore_check_failed")
    require(not ignored.stdout, "ignored_tracked_source")
    files: dict[str, str] = {}
    require(len(names) <= 10000, "source_inventory_too_large")
    for name in names:
        if name == MANIFEST:
            # It is not hashed into itself but must still be a regular safe file.
            safe_file(root, name)
            continue
        path = safe_file(root, name)
        require(path.stat().st_size <= 32 * 1024 * 1024, "source_file_too_large")
        files[name] = sha256(path.read_bytes())
    require(all(name in files for name in ANCHORS), "required_source_missing")
    base = git(root, ["rev-parse", "HEAD"]).decode().strip()
    require(COMMIT.fullmatch(base) is not None, "invalid_base_commit")
    dirty = bool(
        git(
            root,
            [
                "status",
                "--porcelain",
                "--untracked-files=all",
                "--",
                ".",
                ":(exclude)" + MANIFEST,
            ],
        ).strip()
    )
    return {
        "status": "working_tree_proposal",
        "git_reported_status": "dirty" if dirty else "clean",
        "base_commit": base,
        "source_commit": None,
        "files": files,
        "tree_sha256": canonical_hash(files),
    }


def input_groups(files: dict[str, str]) -> dict[str, dict[str, str]]:
    """Bind parameter-bearing files without importing or executing app code."""
    return {
        "toolchain_and_dependencies": {name: files[name] for name in ANCHORS[1:8]},
        "synthetic_data": {
            name: value for name, value in files.items() if name.startswith("data/")
        },
        "model_prompt_and_generation": {
            name: value
            for name, value in files.items()
            if name == "data/retrieval/n13-model.json"
            or name.startswith(("backend/app/answers/", "backend/app/cloud/"))
        },
        "retrieval": {
            name: value
            for name, value in files.items()
            if name.startswith("backend/app/retrieval/")
        },
        "scorer_and_public_protocol": {
            name: value
            for name, value in files.items()
            if name.startswith("evals/")
            or name in {"docs/eval-protocol.md", "docs/security-regressions.md"}
        },
        "tools_permissions_workflow": {
            name: value
            for name, value in files.items()
            if name.startswith(
                (
                    "backend/app/agent/",
                    "backend/app/auth/",
                    "backend/app/authz/",
                    "backend/app/tools/",
                    "backend/app/tickets/",
                    "backend/app/worker/",
                    "backend/app/security/",
                    "backend/app/analytics/",
                )
            )
        },
        "deployment_configuration": {
            name: value
            for name, value in files.items()
            if name.startswith(("infra/", ".github/workflows/", "backend/migrations/"))
            or name
            in {
                "backend/Dockerfile",
                "frontend/Dockerfile",
                "frontend/nginx.conf",
                "compose.yaml",
                ".env.example",
                ".dockerignore",
                "alembic.ini",
            }
        },
        "acceptance_criteria": {CRITERIA: files[CRITERIA]},
    }


def proposal(root: Path, created_at: str | None = None) -> dict[str, Any]:
    snapshot = source(root)
    document: dict[str, Any] = {
        "schema_version": "opspilot-rc-proposal-v1",
        "status": "proposed",
        "created_at": created_at or datetime.now(UTC).isoformat(),
        "source": snapshot,
        "inputs": input_groups(snapshot["files"]),
        "gate": {"id": "G4", "status": "blocked", "release_ready": False},
        "approved_release": {
            "commit": None,
            "registry_digests": None,
            "human_freeze_decision": None,
            "independent_review": None,
            "owner_acceptance": None,
        },
        "limitations": list(LIMITATIONS),
    }
    document["manifest_sha256"] = canonical_hash(document)
    return document


def verify(root: Path) -> dict[str, str]:
    path = safe_file(root, MANIFEST)
    document = read_json(path)
    require(isinstance(document, dict), "invalid_manifest")
    created_at = document.get("created_at")
    require(isinstance(created_at, str), "invalid_manifest_time")
    try:
        parsed = datetime.fromisoformat(created_at)
    except ValueError as error:
        raise EvidenceError("invalid_manifest_time") from error
    require(parsed.tzinfo is not None, "unqualified_manifest_time")
    # Full structural equality rejects unknown approval fields and stale hashes,
    # not merely an attacker-supplied self-consistent digest.
    require(document == proposal(root, created_at), "proposal_mismatch")
    return {
        "status": "proposal_verified",
        "g4": "blocked",
        "source_sha256": document["source"]["tree_sha256"],
        "manifest_sha256": document["manifest_sha256"],
    }


def prepare(root: Path) -> dict[str, str]:
    destination = root / MANIFEST
    require(
        not destination.exists()
        and not any(p.is_symlink() for p in (destination, *destination.parents)),
        "manifest_output_exists_or_symlink",
    )
    document = proposal(root)
    destination.parent.mkdir(exist_ok=True)
    with destination.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
    return verify(root)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "verify"))
    arguments_parsed = parser.parse_args(arguments)
    try:
        result = (
            prepare(ROOT) if arguments_parsed.command == "prepare" else verify(ROOT)
        )
    except (
        EvidenceError,
        OSError,
        UnicodeError,
        json.JSONDecodeError,
        subprocess.SubprocessError,
    ):
        # Avoid echoing source paths, content, subprocess output or credential data.
        print(json.dumps({"status": "invalid_proposal", "g4": "blocked"}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
