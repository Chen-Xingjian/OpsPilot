"""Explicit local stdio entry point; no HTTP transport or production activation."""

import logging
import os
import sys

import anyio
from mcp.server.stdio import stdio_server

from app.tools.mcp.config import TrustedBinding
from app.tools.mcp.server import build_server


async def serve(binding: TrustedBinding) -> None:
    server = build_server(binding)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream, write_stream, server.create_initialization_options()
        )


def main() -> None:
    # Protocol/parser dependency logs may include raw requests. Expose only the
    # fixed startup diagnostic below; application errors are bounded tool codes.
    logging.disable(logging.CRITICAL)
    try:
        binding = TrustedBinding.from_environment(os.environ)
        anyio.run(serve, binding)
    except Exception:
        print("Local MCP unavailable; no credentials printed.", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
