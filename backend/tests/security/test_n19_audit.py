"""Safe audit sinks and real local stdio refusals; no provider or database calls."""

import asyncio
import json
import logging
import os
import subprocess
import sys
from time import monotonic
from typing import Any, cast

import anyio
import pytest

from app.security import audit
from app.tools.mcp.client import _audit_stderr, _AuditLines, connect
from app.tools.mcp.config import TrustedBinding
from app.tools.mcp.server import child_environment

SENTINEL = "n19-private-token-input-should-never-be-logged"
BINDING = TrustedBinding(
    "postgresql+psycopg://127.0.0.1/opspilot_n07_audit", "A" * 43, "audit-run"
)


def record(code: str = "unknown_tool", **changes: Any) -> bytes:
    value = {
        "schema_version": "opspilot-security-audit-v1",
        "event": "security_rejection",
        "boundary": "mcp_stdio",
        "code": code,
        **changes,
    }
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def events(capture: pytest.CaptureFixture[str]) -> list[dict[str, str]]:
    output = capture.readouterr()
    assert output.out == ""
    assert SENTINEL not in output.err
    return [json.loads(line) for line in output.err.splitlines()]


def test_only_fixed_classifications_reach_stderr_when_dependency_logs_are_disabled(
    capfd: pytest.CaptureFixture[str],
) -> None:
    previous = logging.root.manager.disable
    try:
        logging.disable(logging.CRITICAL)
        logging.getLogger("mcp.parser").critical(SENTINEL)
        audit.audit_rejection("mcp_stdio", "unknown_tool")
        audit.audit_rejection("answer_generation", "invalid_output")
    finally:
        logging.disable(previous)
    actual = events(capfd)
    assert [item["code"] for item in actual] == ["unknown_tool", "invalid_output"]
    assert all(
        set(item) == {"schema_version", "event", "boundary", "code"} for item in actual
    )


@pytest.mark.parametrize(
    "boundary,code",
    [
        (SENTINEL, "unknown_tool"),
        ("mcp_stdio", SENTINEL),
        ("mcp_stdio", "tool_not_allowed"),
        ("answer_generation", "unknown_tool"),
        (None, "unknown_tool"),
        ("mcp_stdio", {"secret": SENTINEL}),
    ],
)
def test_unknown_audit_classifications_never_render_the_input(
    boundary: object, code: object, capfd: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(ValueError) as caught:
        audit.audit_rejection(cast(str, boundary), cast(str, code))
    assert str(caught.value) == "Unsupported security audit classification"
    assert events(capfd) == []


@pytest.mark.parametrize(
    "line",
    [
        SENTINEL.encode(),
        b"\xff\xff",
        b"[" * 500,
        record(extra=SENTINEL),
        record(boundary="answer_generation", code="invalid_output"),
        record(code=SENTINEL),
        record(event=SENTINEL),
        record(schema_version=SENTINEL),
        record() + SENTINEL.encode(),
        record()[:-1] + b',"code":"unknown_tool"}',
        record().replace(b'"code":"unknown_tool"', b'"code":["unknown_tool"]'),
        b" " * 513,
    ],
)
def test_untrusted_stderr_cannot_impersonate_a_canonical_audit_event(
    line: bytes, capfd: pytest.CaptureFixture[str]
) -> None:
    assert audit.forward_mcp_audit(line) is False
    assert events(capfd) == []


def test_fragmented_and_oversized_lines_have_bounded_storage_and_event_count(
    capfd: pytest.CaptureFixture[str],
) -> None:
    decoder = _AuditLines()
    for _ in range(512):
        decoder.feed((SENTINEL * 80).encode())
        assert len(decoder.pending) <= audit.MAX_RECORD_BYTES
    decoder.feed(b"\n")
    safe = record() + b"\n"
    for byte in safe:
        decoder.feed(bytes([byte]))
    for _ in range(100):
        decoder.feed(safe)
    actual = events(capfd)
    assert len(actual) == decoder.forwarded == 64
    assert all(item["code"] == "unknown_tool" for item in actual)
    assert decoder.pending == b""


def test_real_child_stderr_is_drained_without_forwarding_raw_or_oversized_text(
    capfd: pytest.CaptureFixture[str],
) -> None:
    child = (
        "import os; "
        f"os.write(2, {SENTINEL.encode()!r} * 50000); "
        f"os.write(2, {b'\n' + record() + b'\n'!r})"
    )

    async def attempt() -> None:
        with anyio.fail_after(5):
            async with _audit_stderr() as sink:
                result = await anyio.run_process(
                    [sys.executable, "-c", child], stderr=sink, check=False
                )
                assert result.returncode == 0
                assert result.stdout == b""

    asyncio.run(attempt())
    assert events(capfd) == [json.loads(record())]


@pytest.mark.parametrize(
    "name,arguments,code,audit_code",
    [
        (SENTINEL, {"sql": SENTINEL}, "UNKNOWN_TOOL", "unknown_tool"),
        (
            "lookup_order",
            {"order_id": "syn-order-000101", "session_token": SENTINEL},
            "INVALID_REQUEST",
            "invalid_arguments",
        ),
        (
            "lookup_order",
            {"order_id": SENTINEL * 3},
            "INVALID_REQUEST",
            "invalid_arguments",
        ),
    ],
)
def test_actual_stdio_rejection_keeps_protocol_valid_and_retains_only_safe_audit(
    name: str,
    arguments: dict[str, Any],
    code: str,
    audit_code: str,
    capfd: pytest.CaptureFixture[str],
) -> None:
    async def attempt() -> None:
        with anyio.fail_after(6):
            async with connect(BINDING) as client:
                result = await client.call_tool(name, arguments)
                assert result.is_error is True
                assert result.structured_content == {"error": code}
                assert result.content[0].type == "text"
                assert result.content[0].text == code
                assert SENTINEL not in result.model_dump_json()
                # The same stdio connection remains intact after refusal.
                tools = await client.list_tools()
                assert [tool.name for tool in tools.tools] == ["lookup_order"]

    asyncio.run(attempt())
    assert events(capfd) == [json.loads(record(audit_code))]


@pytest.mark.parametrize(
    "wire",
    [
        b'{"jsonrpc":"2.0","id":1,"method": ' + SENTINEL.encode() + b"}\n",
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": {"secret": SENTINEL}}).encode()
        + b"\n",
    ],
)
def test_malformed_wire_envelope_does_not_leak_parser_diagnostics(
    wire: bytes,
) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "app.tools.mcp"],
        input=wire,
        capture_output=True,
        env=child_environment(BINDING),
        timeout=5,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout == b""
    assert result.stderr == b""


def test_stderr_shutdown_is_bounded_even_when_an_inherited_writer_stays_open() -> None:
    async def attempt() -> None:
        held_fd: int | None = None
        started = monotonic()
        try:
            with anyio.fail_after(2):
                async with _audit_stderr() as sink:
                    held_fd = os.dup(sink.fileno())
            assert monotonic() - started < 1.5
        finally:
            if held_fd is not None:
                os.close(held_fd)

    asyncio.run(attempt())
