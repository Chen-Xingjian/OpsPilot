"""Verify the local cloud-preparation runner never inherits execution authority."""

import json
import os
import platform
import sys
from pathlib import Path

import pytest
from scripts import cloud_preflight as check
from scripts import setup_cloud_tools as setup
from scripts.setup_cloud_tools import ROOT


def test_environment_strips_credentials_and_terraform_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "AWS_ACCESS_KEY_ID",
        "AWS_PROFILE",
        "AWS_ENDPOINT_URL",
        "TF_VAR_account_id",
        "TF_CLI_ARGS",
        "TF_CLI_ARGS_test",
        "HTTPS_PROXY",
        "TF_PLUGIN_CACHE_DIR",
    ):
        monkeypatch.setenv(name, "untrusted-test-value")
    environment = check.isolated_environment(tmp_path)
    assert not set(environment) & {
        "AWS_ACCESS_KEY_ID",
        "AWS_PROFILE",
        "AWS_ENDPOINT_URL",
        "TF_VAR_account_id",
        "TF_CLI_ARGS",
        "TF_CLI_ARGS_test",
        "HTTPS_PROXY",
        "TF_PLUGIN_CACHE_DIR",
    }
    assert environment["AWS_CONFIG_FILE"] == "/dev/null"
    assert environment["AWS_EC2_METADATA_DISABLED"] == "true"
    assert Path(environment["TF_CLI_CONFIG_FILE"]).read_text() == (
        "disable_checkpoint = true\n"
    )


@pytest.mark.parametrize(
    "name", ["../escape", "qa/n21-a/nested", "qa/old", "/tmp/n21-x"]
)
def test_output_rejects_outside_or_nested_paths(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError, match="fresh immediate"):
        check.reserve_output(tmp_path, name)


def test_existing_output_is_preserved(tmp_path: Path) -> None:
    target = check.reserve_output(tmp_path, "qa/n21-test")
    (target / "summary.json").write_text("original")
    with pytest.raises(FileExistsError):
        check.reserve_output(tmp_path, "qa/n21-test")
    assert (target / "summary.json").read_text() == "original"


def test_source_copy_excludes_owner_inputs_and_state(tmp_path: Path) -> None:
    source = tmp_path / "infra/test"
    source.mkdir(parents=True)
    (source / "main.tf").write_text("terraform {}\n")
    (source / ".terraform.lock.hcl").write_text("# pin\n")
    (source / "owner.auto.tfvars").write_text('sensitive = "do not load"')
    (source / "terraform.tfstate").write_text("do not load")
    (source / "safe.tftest.hcl").write_text(
        'mock_provider "aws" {} run "check" { command = plan }'
    )
    output = tmp_path / "output"
    output.mkdir()
    staged = check.stage_stack(tmp_path, "infra/test", output)
    assert sorted(p.name for p in staged.iterdir()) == [
        ".terraform.lock.hcl",
        "main.tf",
        "safe.tftest.hcl",
    ]


@pytest.mark.parametrize(
    "body",
    [
        'run "bad" { command = plan }',
        'mock_provider "aws" {}\nrun "bad" { command = apply }',
        'mock_provider "aws" {}\nrun "bad" {}',
    ],
)
def test_reject_nonmock_or_apply_tests(tmp_path: Path, body: str) -> None:
    source = tmp_path / "infra/test"
    source.mkdir(parents=True)
    (source / "test.tftest.hcl").write_text(body)
    output = tmp_path / "output"
    output.mkdir()
    with pytest.raises(ValueError):
        check.stage_stack(tmp_path, "infra/test", output)


def test_actual_failure_keeps_original_log(tmp_path: Path) -> None:
    log = tmp_path / "failure.log"
    result = check.execute(
        [sys.executable, "-c", "print('original failure'); raise SystemExit(7)"],
        {},
        log,
    )
    assert result["returncode"] == 7
    assert result["timed_out"] is False
    assert log.read_text().strip() == "original failure"
    assert result["log_sha256"]


def test_timeout_never_passes_after_zero_exit(tmp_path: Path) -> None:
    code = (
        "import signal,time,sys; "
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); "
        "print('ready',flush=True); time.sleep(20)"
    )
    result = check.execute(
        [sys.executable, "-c", code], {}, tmp_path / "timeout.log", timeout=0.3
    )
    assert result["timed_out"] is True
    assert result["returncode"] == 0


def test_setup_keeps_mismatched_existing_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = tmp_path / "terraform"
    binary.write_text("unknown binary")
    monkeypatch.setattr(setup, "TARGET", binary)
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    with pytest.raises(ValueError, match="checksum mismatch"):
        setup.install(check_only=True)
    assert binary.read_text() == "unknown binary"


def test_runner_failure_is_reported_not_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(check, "verified_bytes", lambda *_: b"verified-test-binary")
    monkeypatch.setattr(check, "fingerprint", lambda _: {"main.tf": "test-hash"})
    monkeypatch.setattr(check, "stage_stack", lambda *_: tmp_path)
    monkeypatch.setattr(
        check, "execute", lambda *a: {"returncode": 3, "timed_out": False}
    )
    assert check.run("qa/n21-first") == 1
    result = json.loads((tmp_path / "qa/n21-first/summary.json").read_text())
    assert result["status"] == "failed"
    assert result["account_plan"] is False
    assert result["apply"] is False
    assert len(result["checks"]) == 1


def test_runner_commands_have_no_apply_or_account_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(check, "verified_bytes", lambda *_: b"verified-test-binary")
    monkeypatch.setattr(check, "fingerprint", lambda _: {"main.tf": "test-hash"})
    monkeypatch.setattr(check, "stage_stack", lambda *_: tmp_path)

    def completed(command: list[str], *_: object) -> dict[str, object]:
        commands.append(command)
        return {"returncode": 0, "timed_out": False}

    monkeypatch.setattr(check, "execute", completed)
    assert check.run("qa/n21-first") == 0
    assert [c[2] for c in commands] == ["fmt", "init", "validate", "test"] * 2
    assert all(
        "-backend=false" in c and "-lockfile=readonly" in c
        for c in commands
        if "init" in c
    )
    assert not any("apply" in c or "plan" in c for c in commands)
    assert os.stat(tmp_path / "qa/n21-first").st_mode & 0o077 == 0


@pytest.mark.parametrize(
    "body",
    [
        '# mock_provider "aws" {}\nrun "x" { command = plan }',
        '/* mock_provider "aws" {} */\nrun "x" { command = plan }',
        'mock_provider "aws" { alias = "fake" }\nrun "x" { command = plan }',
        (
            'mock_provider "aws" {}\nprovider "aws" { alias = "real" }\n'
            'run "x" { command = plan }'
        ),
        (
            'mock_provider "aws" {}\nrun "x" { command = plan '
            "providers = { aws = aws.real } }"
        ),
        (
            'mock_provider "aws" {}\nrun "x" { command = plan '
            'module { source = "../real" } }'
        ),
        'mock_provider "aws" {}\nrun "x" { variables { command = plan } }',
    ],
)
def test_mock_guard_rejects_comments_aliases_and_nested_decoys(body: str) -> None:
    with pytest.raises(ValueError):
        check.validate_mock_fixture(body)


def test_mock_guard_keeps_quoted_comments_and_escaped_strings() -> None:
    check.validate_mock_fixture(
        'mock_provider "aws" {}\n'
        'variables { url = "https://example.com/#source" }\n'
        'run "x" { command = plan assert { error_message = "say \\"provider\\"" } }'
    )


def test_stop_cleanup_tolerates_exited_process(tmp_path: Path) -> None:
    result = check.execute([sys.executable, "-c", "pass"], {}, tmp_path / "exit.log")
    assert result["returncode"] == 0
    assert result["interrupted"] is False


def test_keyboard_interrupt_marks_failure_and_cleans_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    original = subprocess.Popen.wait
    calls = 0

    def interrupt_once(
        self: subprocess.Popen[str], timeout: float | None = None
    ) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise KeyboardInterrupt
        return original(self, timeout=timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupt_once)
    result = check.execute(
        [sys.executable, "-c", "import time; time.sleep(20)"],
        {},
        tmp_path / "cancel.log",
    )
    assert result["interrupted"] is True
    assert calls >= 2


def test_nested_terraform_template_is_staged_and_fingerprinted(tmp_path: Path) -> None:
    for stack in check.STACKS:
        source = tmp_path / stack
        (source / "bootstrap").mkdir(parents=True)
        (source / "bootstrap/node.yaml.tftpl").write_text("kind: NodePool\n")
        (source / "test.tftest.hcl").write_text(
            'mock_provider "aws" {} run "check" { command = plan }'
        )
    (tmp_path / "scripts").mkdir()
    for name in (
        "cloud_preflight.py",
        "setup_cloud_tools.py",
        "setup_container_tools.py",
        "cloud-plan-check.sh",
    ):
        (tmp_path / "scripts" / name).write_text("test")
    output = tmp_path / "output"
    output.mkdir()
    staged = check.stage_stack(tmp_path, "infra/terraform", output)
    assert (staged / "bootstrap/node.yaml.tftpl").read_text() == "kind: NodePool\n"
    before = check.fingerprint(tmp_path)
    (tmp_path / "infra/terraform/bootstrap/node.yaml.tftpl").write_text("changed")
    assert before != check.fingerprint(tmp_path)


def test_stack_without_tests_is_not_successful(tmp_path: Path) -> None:
    source = tmp_path / "infra/test"
    source.mkdir(parents=True)
    (source / "main.tf").write_text("terraform {}")
    output = tmp_path / "output"
    output.mkdir()
    with pytest.raises(ValueError, match="explicit mock plan tests"):
        check.stage_stack(tmp_path, "infra/test", output)


def test_real_project_fixtures_are_supported() -> None:
    for stack in check.STACKS:
        fixtures = list((ROOT / stack / "tests").glob("*.tftest.hcl"))
        assert fixtures
        for fixture in fixtures:
            check.validate_mock_fixture(fixture.read_text())


def test_plan_time_resource_override_keeps_mock_provider() -> None:
    check.validate_mock_fixture(
        'mock_provider "aws" { override_during = plan }\n'
        'override_resource { target = aws_s3_bucket.test values = { id = "mock" } }\n'
        'run "x" { command = plan }'
    )


def test_module_override_is_not_supported() -> None:
    with pytest.raises(ValueError):
        check.validate_mock_fixture(
            'mock_provider "aws" {}\n'
            "override_module { target = module.real outputs = {} }\n"
            'run "x" { command = plan }'
        )


@pytest.mark.parametrize("body", ["mock_provider", "run", 'mock_provider "aws"'])
def test_truncated_fixture_is_a_recordable_validation_failure(body: str) -> None:
    with pytest.raises(ValueError):
        check.validate_mock_fixture(body)


def test_platform_pins_preserve_darwin_and_select_verified_linux() -> None:
    darwin = setup.pin_for_platform("Darwin", "arm64")
    assert darwin.binary_sha256 == setup.BINARY_SHA256
    assert darwin.archive_sha256 == setup.ARCHIVE_SHA256
    assert darwin.url == setup.URL
    for machine in ("x86_64", "amd64"):
        linux = setup.pin_for_platform("Linux", machine)
        assert linux.binary_sha256 == setup.LINUX_BINARY_SHA256
        assert linux.archive_sha256 == setup.LINUX_ARCHIVE_SHA256
        assert linux.url.endswith("terraform_1.16.5_linux_amd64.zip")
        assert linux.binary_sha256 != darwin.binary_sha256


@pytest.mark.parametrize(
    "system,machine", [("Windows", "AMD64"), ("Linux", "aarch64"), ("Darwin", "x86_64")]
)
def test_unreviewed_terraform_platform_is_rejected(system: str, machine: str) -> None:
    with pytest.raises(ValueError, match="reviewed"):
        setup.pin_for_platform(system, machine)


def test_runner_binds_selected_linux_binary_and_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked: list[str] = []
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")

    def verify(_: Path, expected: str) -> bytes:
        checked.append(expected)
        return b"synthetic-verified-tool"

    monkeypatch.setattr(check, "verified_bytes", verify)
    monkeypatch.setattr(check, "fingerprint", lambda _: {"main.tf": "test-hash"})
    monkeypatch.setattr(check, "stage_stack", lambda *_: tmp_path)
    monkeypatch.setattr(
        check, "execute", lambda *a: {"returncode": 0, "timed_out": False}
    )
    assert check.run("qa/n21-linux") == 0
    summary = json.loads((tmp_path / "qa/n21-linux/summary.json").read_text())
    assert checked == [setup.LINUX_BINARY_SHA256]
    assert summary["terraform_binary_sha256"] == setup.LINUX_BINARY_SHA256
    assert summary["terraform_platform"] == "linux_amd64"
    assert summary["account_plan"] is False
    assert summary["apply"] is False


def test_linux_setup_rejects_a_darwin_or_unknown_existing_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = tmp_path / "terraform"
    binary.write_bytes(b"wrong-platform-or-unreviewed-binary")
    monkeypatch.setattr(setup, "TARGET", binary)
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    with pytest.raises(ValueError, match="checksum mismatch"):
        setup.install(check_only=True)
    assert binary.read_bytes() == b"wrong-platform-or-unreviewed-binary"
