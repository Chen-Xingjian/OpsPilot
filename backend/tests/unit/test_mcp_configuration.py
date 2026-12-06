"""Fail-closed local adapter activation and typed input boundaries."""

import asyncio
import os
import subprocess
import sys

import pytest
from pydantic import ValidationError

from app.db.migrate import ROOT
from app.tools.mcp.client import connect
from app.tools.mcp.config import TrustedBinding
from app.tools.mcp.schema import OrderInput

URL = "postgresql+psycopg://127.0.0.1/opspilot_n07_mcp"


@pytest.mark.parametrize(
    "environment",
    [
        {},
        {"OPSPILOT_ENV": "production", "OPSPILOT_MCP_ENABLED": "local-read-only"},
        {"OPSPILOT_ENV": "development"},
        {"OPSPILOT_ENV": "development", "OPSPILOT_MCP_ENABLED": "local-read-only"},
    ],
)
def test_disabled_or_incomplete_binding(environment: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        TrustedBinding.from_environment(environment)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://remote.example/opspilot_n07_mcp",
        "postgresql+psycopg://127.0.0.1/production",
        "postgresql+psycopg://127.0.0.1/opspilot_n07_mcp?host=remote.example",
    ],
)
def test_non_local_database_binding_is_rejected(url: str) -> None:
    with pytest.raises(ValueError, match="Invalid local MCP host binding"):
        TrustedBinding(url, "A" * 43, "run-a")


def test_credentials_are_not_part_of_repr() -> None:
    binding = TrustedBinding(URL, "A" * 43, "run-a")
    assert URL not in repr(binding)
    assert "A" * 43 not in repr(binding)


def test_model_cannot_supply_identity_or_sql() -> None:
    for field in ("user_id", "org_id", "session_token", "run_id", "sql", "command"):
        with pytest.raises(ValidationError):
            OrderInput.model_validate({"order_id": "syn-order-000101", field: "forged"})


def test_production_entrypoint_exits_without_starting_transport() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "app.tools.mcp"],
        input=b"",
        capture_output=True,
        env={
            **os.environ,
            "PYTHONPATH": f"{ROOT / 'backend'}:{ROOT}",
            "OPSPILOT_ENV": "production",
            "OPSPILOT_MCP_ENABLED": "local-read-only",
            "OPSPILOT_MCP_SESSION_TOKEN": "secret",
        },
        check=False,
        timeout=5,
    )
    assert result.returncode == 1
    assert result.stdout == b""
    assert result.stderr == b"Local MCP unavailable; no credentials printed.\n"


def test_production_host_helper_is_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSPILOT_ENV", "production")

    async def attempt() -> None:
        async with connect(TrustedBinding(URL, "A" * 43, "run-a")):
            pytest.fail("Production must not start MCP")

    with pytest.raises(ValueError, match="disabled"):
        asyncio.run(attempt())
