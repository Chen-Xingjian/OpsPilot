"""Trusted local host helper with fixed executable and bounded stdio lifetime."""

import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TextIO

import anyio
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

from app.db.migrate import ROOT
from app.security.audit import MAX_RECORD_BYTES, forward_mcp_audit
from app.tools.mcp import PROTOCOL_VERSION
from app.tools.mcp.config import TrustedBinding
from app.tools.mcp.server import child_environment


class _AuditLines:
    """At most one bounded line and 64 forwarded diagnostics per connection."""

    def __init__(self) -> None:
        self.pending = bytearray()
        self.dropping = False
        self.forwarded = 0

    def feed(self, chunk: bytes) -> None:
        for value in chunk:
            if value == 10:
                if not self.dropping and self.forwarded < 64:
                    self.forwarded += int(forward_mcp_audit(bytes(self.pending)))
                self.pending.clear()
                self.dropping = False
            elif not self.dropping:
                if len(self.pending) == MAX_RECORD_BYTES:
                    self.pending.clear()
                    self.dropping = True
                else:
                    self.pending.append(value)


@asynccontextmanager
async def _audit_stderr() -> AsyncIterator[TextIO]:
    """Drain child stderr without blocking or forwarding its untrusted content."""
    read_fd, write_fd = os.pipe()
    os.set_blocking(read_fd, False)
    writer = os.fdopen(write_fd, "w")
    finished = anyio.Event()
    decoder = _AuditLines()

    async def receive() -> None:
        try:
            while True:
                await anyio.wait_readable(read_fd)
                try:
                    chunk = os.read(read_fd, 4096)
                except BlockingIOError:
                    continue
                if not chunk:
                    return
                decoder.feed(chunk)
        finally:
            finished.set()

    try:
        async with anyio.create_task_group() as group:
            group.start_soon(receive)
            try:
                yield writer
            finally:
                writer.close()
                with anyio.move_on_after(0.25, shield=True):
                    await finished.wait()
                group.cancel_scope.cancel()
    finally:
        writer.close()
        os.close(read_fd)


@asynccontextmanager
async def connect(binding: TrustedBinding) -> AsyncIterator[Client]:
    """Never accept a model-selected executable, environment or remote endpoint."""
    if os.environ.get("OPSPILOT_ENV", "development") != "development":
        raise ValueError("Local read-only MCP is disabled")
    environment = child_environment(binding)
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.tools.mcp"],
        env=environment,
        cwd=str(ROOT),
    )
    # Only canonical allowlisted audit events survive the bounded stderr parser.
    async with (
        _audit_stderr() as errlog,
        Client(
            stdio_client(parameters, errlog=errlog),
            read_timeout_seconds=4,
            cache=None,
        ) as client,
    ):
        if client.protocol_version != PROTOCOL_VERSION:
            raise ValueError("Unsupported local MCP protocol version")
        yield client
