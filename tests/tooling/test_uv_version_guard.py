"""Check exact pinned uv versions while allowing its documented build suffix."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "output,expected",
    [
        ("uv 0.12.23", 0),
        ("uv 0.12.23 (46b84fd0b 2026-10-03)", 0),
        ("uv 0.12.23 (46b84fd0b 2026-10-03 aarch64-apple-darwin)", 0),
        ("uv 0.12.24", 1),
        ("uv 0.12.22 (46b84fd0b 2026-10-03)", 1),
        ("uv 0.12.23 unexpected", 1),
        ("not-uv 0.12.23", 1),
        ("uv 0.12.23 (arbitrary text)", 1),
        ("uv 0.12.23 (46b84fd0b 2026-10-03) trailing", 1),
        ("uv 0.12.23\nsecond output", 1),
        ("uv 0.12.230", 1),
        ("uv 00.12.23", 1),
        ("uv 0.12.23 (46b84fd0b 2026-10-03 ../../fake)", 1),
        ("uv 0.12.23 (46b84fd0b 2026-10-03 $(touch marker))", 1),
    ],
)
def test_uv_guard(tmp_path: Path, output: str, expected: int) -> None:
    executable = tmp_path / "uv"
    executable.write_text('#!/bin/sh\nprintf "%s\\n" "$OPSPILOT_TEST_UV_OUTPUT"\n')
    executable.chmod(0o700)
    environment = dict(os.environ, OPSPILOT_TEST_UV_OUTPUT=output)
    result = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1/scripts/env.sh"; PATH="$2:$PATH"; opspilot_check_uv_version',
            "test",
            str(ROOT),
            str(tmp_path),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        check=False,
    )
    assert result.returncode == expected
    assert not result.stdout
    assert not (ROOT / "marker").exists()
