"""One stdio tool over the existing current-authority domain lookup."""

import json
import os
import subprocess
import sys
from typing import Any

import anyio
from mcp import types
from mcp.server import Server, ServerRequestContext
from pydantic import ValidationError

from app.db.migrate import ROOT
from app.security.audit import audit_rejection
from app.tools.mcp.config import TrustedBinding
from app.tools.mcp.schema import OrderInput

CALL_SECONDS = 1.5


def _error(code: str) -> types.CallToolResult:
    return types.CallToolResult(
        is_error=True,
        content=[types.TextContent(type="text", text=code)],
        structured_content={"error": code},
    )


def child_environment(binding: TrustedBinding) -> dict[str, str]:
    """An explicit environment; no inherited provider key or telemetry exporter."""
    return {
        "PATH": os.defpath,
        "OPSPILOT_ENV": "development",
        "OPSPILOT_MCP_ENABLED": "local-read-only",
        "OPSPILOT_DATABASE_URL": binding.database_url,
        "OPSPILOT_MCP_SESSION_TOKEN": binding.session_token,
        "OPSPILOT_MCP_RUN_ID": binding.run_id,
        "PYTHONPATH": f"{ROOT / 'backend'}:{ROOT}",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OTEL_SDK_DISABLED": "true",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
    }


def build_server(binding: TrustedBinding) -> Server[Any]:
    """A read process is killed and reaped on deadline or client cancellation."""
    limiter = anyio.CapacityLimiter(1)

    async def list_tools(
        context: ServerRequestContext[Any],
        params: types.PaginatedRequestParams | None,
    ) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name="lookup_order",
                    description=(
                        "Read an owned synthetic order using the host-bound current "
                        "session and originating run. This never creates an action."
                    ),
                    input_schema=OrderInput.model_json_schema(),
                    annotations=types.ToolAnnotations(
                        read_only_hint=True,
                        destructive_hint=False,
                        idempotent_hint=True,
                        open_world_hint=False,
                    ),
                )
            ]
        )

    async def call_tool(
        context: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        if params.name != "lookup_order":
            audit_rejection("mcp_stdio", "unknown_tool")
            return _error("UNKNOWN_TOOL")
        try:
            parsed = OrderInput.model_validate(params.arguments)
        except ValidationError:
            audit_rejection("mcp_stdio", "invalid_arguments")
            return _error("INVALID_REQUEST")
        try:
            with anyio.fail_after(CALL_SECONDS):
                async with limiter:
                    # anyio.run_process kills and waits for its exact child on
                    # cancellation. No thread retains authority after timeout.
                    result = await anyio.run_process(
                        [sys.executable, "-m", "app.tools.mcp.lookup"],
                        input=parsed.model_dump_json().encode(),
                        stderr=subprocess.DEVNULL,
                        env=child_environment(binding),
                        cwd=ROOT,
                        check=False,
                    )
            if result.returncode != 0 or len(result.stdout) > 4096:
                audit_rejection("mcp_stdio", "invalid_output")
                return _error("TOOL_UNAVAILABLE")
            payload = json.loads(result.stdout)
            if not isinstance(payload, dict):
                audit_rejection("mcp_stdio", "invalid_output")
                return _error("TOOL_UNAVAILABLE")
            if "error" in payload:
                if payload["error"] not in {
                    "UNAUTHENTICATED",
                    "FORBIDDEN",
                    "NOT_FOUND",
                    "INVALID_REQUEST",
                    "AUTH_CONTEXT_EXPIRED",
                    "TOOL_UNAVAILABLE",
                }:
                    audit_rejection("mcp_stdio", "invalid_output")
                    return _error("TOOL_UNAVAILABLE")
                return _error(payload["error"])
        except TimeoutError:
            return _error("TOOL_TIMEOUT")
        except (OSError, ValueError, TypeError):
            audit_rejection("mcp_stdio", "invalid_output")
            return _error("TOOL_UNAVAILABLE")
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="Owned order retrieved.")],
            structured_content=payload,
        )

    return Server(
        "OpsPilot local read-only tools",
        version="1.0.0",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )
