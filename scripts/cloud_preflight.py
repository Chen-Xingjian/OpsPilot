"""Run offline N21 checks in a fresh directory without cloud credentials or apply."""

import argparse
import hashlib
import json
import os
import platform
import re
import resource
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from scripts.setup_cloud_tools import ROOT, TARGET, VERSION, pin_for_platform
from scripts.setup_container_tools import verified_bytes

STACKS = ("infra/state-bootstrap", "infra/terraform")


def isolated_environment(output: Path) -> dict[str, str]:
    """Do not inherit AWS, TF_VAR, TF_CLI, proxy, endpoint or provider overrides."""
    config = output / "terraform.rc"
    config.write_text("disable_checkpoint = true\n", encoding="utf-8")
    return {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "TMPDIR": tempfile.gettempdir(),
        "TF_CLI_CONFIG_FILE": str(config),
        "TF_IN_AUTOMATION": "1",
        "TF_INPUT": "0",
        "CHECKPOINT_DISABLE": "1",
        "AWS_EC2_METADATA_DISABLED": "true",
        "AWS_CONFIG_FILE": "/dev/null",
        "AWS_SHARED_CREDENTIALS_FILE": "/dev/null",
    }


def reserve_output(root: Path, requested: str) -> Path:
    output = (root / requested).absolute()
    qa = root / "qa"
    if output.parent != qa or not output.name.startswith("n21-"):
        raise ValueError("Use a fresh immediate qa/n21-* output directory")
    if any(path.is_symlink() for path in (output, *output.parents)):
        raise ValueError("Output paths must not contain symbolic links")
    qa.mkdir(exist_ok=True)
    output.mkdir(mode=0o700)
    return output


def stop_group(process: subprocess.Popen[str]) -> None:
    """Boundedly terminate owned provider children even after the parent exits."""
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    finally:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)


def limit_file_output() -> None:
    """Cap each child-created file at 32 MiB, including diagnostic logs."""
    resource.setrlimit(resource.RLIMIT_FSIZE, (33_554_432, 33_554_432))


def execute(
    command: list[str], env: dict[str, str], log: Path, *, timeout: float = 240
) -> dict[str, object]:
    started = time.monotonic()
    timed_out = False
    interrupted = False
    # Provider downloads exceed the diagnostic cap; init logs are still bounded
    # by the 240-second deadline. No account operation is part of init.
    file_limit = None if "init" in command else limit_file_output
    with log.open("x", encoding="utf-8") as handle:
        process: subprocess.Popen[str] = subprocess.Popen(
            command,
            stdout=handle,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            text=True,
            preexec_fn=file_limit,
        )
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        except KeyboardInterrupt:
            interrupted = True
        finally:
            stop_group(process)
    return {
        "command": command,
        "returncode": process.returncode,
        "timed_out": timed_out,
        "interrupted": interrupted,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "log": log.name,
        "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
    }


def test_tokens(content: str) -> list[str]:
    """Tokenize the supported fixture grammar, excluding comments and strings."""
    pattern = (
        r'"(?:\\.|[^"\\])*"|//[^\n]*|\#[^\n]*|/\*[\s\S]*?\*/|[A-Za-z_][\w-]*|[^\s]'
    )
    return [
        token
        for token in re.findall(pattern, content)
        if not token.startswith(("//", "#", "/*"))
    ]


def validate_mock_fixture(content: str) -> None:
    tokens = test_tokens(content)
    if any(token in {"provider", "providers", "alias", "module"} for token in tokens):
        raise ValueError(
            "Real providers, aliases and modules are forbidden in fixtures"
        )
    cursor, mock_count, run_count = 0, 0, 0
    while cursor < len(tokens):
        kind = tokens[cursor]
        if kind not in {
            "mock_provider",
            "variables",
            "run",
            "override_resource",
            "override_data",
        }:
            raise ValueError("Unsupported fixture top-level block")
        cursor += 1
        if kind in {"mock_provider", "run"}:
            if cursor >= len(tokens):
                raise ValueError("Missing fixture label")
            label = tokens[cursor]
            if not label.startswith('"'):
                raise ValueError("A literal fixture label is required")
            if kind == "mock_provider" and label != '"aws"':
                raise ValueError("Every test file must explicitly mock AWS")
            cursor += 1
        if cursor >= len(tokens) or tokens[cursor] != "{":
            raise ValueError("Malformed fixture block")
        cursor += 1
        depth, commands = 1, []
        while cursor < len(tokens) and depth:
            token = tokens[cursor]
            if depth == 1 and token == "command":
                commands.append(tokens[cursor + 1 : cursor + 3])
            depth += (token == "{") - (token == "}")
            cursor += 1
        if depth:
            raise ValueError("Unterminated fixture block")
        if kind == "mock_provider":
            mock_count += 1
        if kind == "run":
            run_count += 1
            if commands != [["=", "plan"]]:
                raise ValueError("Only explicit mocked plan test runs are allowed")
    if mock_count != 1 or run_count == 0:
        raise ValueError("One default mock AWS provider and plan runs are required")


def fingerprint(root: Path) -> dict[str, str]:
    paths: list[Path] = []
    for stack in STACKS:
        paths.extend(
            p
            for p in (root / stack).rglob("*")
            if p.is_file()
            and not any(
                part.startswith(".terraform") and part != ".terraform.lock.hcl"
                for part in p.relative_to(root).parts
            )
            and (
                p.suffix in {".tf", ".hcl", ".tpl", ".tftpl"}
                or p.name.endswith(".tftest.hcl")
            )
        )
    paths.extend(
        root / name
        for name in (
            "scripts/cloud_preflight.py",
            "scripts/setup_cloud_tools.py",
            "scripts/setup_container_tools.py",
            "scripts/cloud-plan-check.sh",
        )
    )
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(paths)
    }


def stage_stack(root: Path, stack: str, output: Path) -> Path:
    """Copy only reviewed sources; never load owner tfvars, state or local plugins."""
    source = root / stack
    target = output / (source.name + "-source")
    target.mkdir()
    fixture_count = 0
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if any(
            part.startswith(".terraform") and part != ".terraform.lock.hcl"
            for part in relative.parts
        ):
            continue
        if not path.is_file():
            continue
        if path.suffix not in {".tf", ".hcl", ".tpl", ".tftpl"}:
            continue
        if path.is_symlink():
            raise ValueError("Infrastructure source symlinks are not allowed")
        if path.name.endswith(".tftest.hcl"):
            validate_mock_fixture(path.read_text())
            fixture_count += 1
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    if fixture_count == 0:
        raise ValueError("Each stack must include explicit mock plan tests")
    return target


def run(requested: str) -> int:
    pin = pin_for_platform(platform.system(), platform.machine())
    verified_bytes(TARGET, pin.binary_sha256)
    output = reserve_output(ROOT, requested)
    env = isolated_environment(output)
    source = fingerprint(ROOT)
    summary: dict[str, object] = {
        "scope": "Offline schema validation and mocked plans only",
        "terraform_version": VERSION,
        "terraform_binary_sha256": pin.binary_sha256,
        "terraform_platform": pin.platform,
        "source_files": source,
        "checks": [],
        "status": "running",
        "aws_account_execution": "not_requested; fixtures are structurally mocked",
        "network_observation": "not_instrumented; public provider downloads permitted",
        "account_plan": False,
        "apply": False,
    }
    checks: list[dict[str, object]] = []
    summary["checks"] = checks
    status = 1
    try:
        for stack in STACKS:
            name = Path(stack).name
            env["TF_DATA_DIR"] = str(output / (name + "-data"))
            staged = stage_stack(ROOT, stack, output)
            commands = [
                ["fmt", "-check", "-recursive"],
                [
                    "init",
                    "-backend=false",
                    "-input=false",
                    "-lockfile=readonly",
                    "-no-color",
                ],
                ["validate", "-no-color"],
                ["test", "-no-color"],
            ]
            for args in commands:
                print(f"Checking {name}: {args[0]}", flush=True)
                result = execute(
                    [str(TARGET), f"-chdir={staged}", *args],
                    env,
                    output / f"{name}-{args[0]}.log",
                )
                checks.append(result)
                if (
                    result["returncode"] != 0
                    or result["timed_out"]
                    or result.get("interrupted")
                ):
                    raise RuntimeError(f"{name} {args[0]} failed; inspect its log")
        if fingerprint(ROOT) != source:
            raise RuntimeError("Source changed during checks; preserve and rerun")
        summary["status"] = "passed"
        status = 0
    except KeyboardInterrupt:
        summary["status"] = "interrupted"
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        summary["status"] = "failed"
        summary["error"] = str(exc)
    finally:
        (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"{summary['status']}: {output / 'summary.json'}", flush=True)
    return status


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    raise SystemExit(run(args.output))


if __name__ == "__main__":
    main()
