"""Fixed security rejection events, independent of suppressed dependency logs."""

import json
import logging
import sys
from typing import Final

SCHEMA: Final = "opspilot-security-audit-v1"
MAX_RECORD_BYTES: Final = 512
_CODES: Final = {
    "answer_generation": frozenset(
        {"invalid_output", "tool_not_allowed", "budget_exhausted"}
    ),
    "mcp_stdio": frozenset({"unknown_tool", "invalid_arguments", "invalid_output"}),
}


class _StderrHandler(logging.Handler):
    """Resolve the current stderr sink at emission; never print logging errors."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            sys.stderr.write(self.format(record) + "\n")
            sys.stderr.flush()
        except (OSError, ValueError):
            # A closed diagnostic sink must not turn a refusal into execution.
            return


# The MCP child suppresses dependency logging because parser errors can contain
# requests. A separate standard-library logging manager keeps this fixed audit
# channel available without re-enabling any dependency or root logger.
_LOGGER = logging.Logger("opspilot.security", level=logging.WARNING)
_LOGGER.manager = logging.Manager(logging.RootLogger(logging.CRITICAL + 1))
_LOGGER.propagate = False
_HANDLER = _StderrHandler()
_HANDLER.setFormatter(logging.Formatter("%(message)s"))
_LOGGER.addHandler(_HANDLER)


def _record(boundary: str, code: str) -> str:
    if (
        type(boundary) is not str
        or type(code) is not str
        or boundary not in _CODES
        or code not in _CODES[boundary]
    ):
        raise ValueError("Unsupported security audit classification")
    return json.dumps(
        {
            "schema_version": SCHEMA,
            "event": "security_rejection",
            "boundary": boundary,
            "code": code,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def audit_rejection(boundary: str, code: str) -> None:
    """Emit only allowlisted classifications; never accept request or error data."""
    _LOGGER.warning(_record(boundary, code))


def forward_mcp_audit(line: bytes) -> bool:
    """Re-emit a bounded canonical MCP event; discard every other child message."""
    if not line or len(line) > MAX_RECORD_BYTES:
        return False
    try:
        item = json.loads(line)
        if not isinstance(item, dict) or item.get("boundary") != "mcp_stdio":
            return False
        code = item.get("code")
        if type(code) is not str:
            return False
        canonical = _record("mcp_stdio", code)
        # Canonical equality also rejects extra/duplicate fields, alternate JSON
        # spellings, trailing bytes, and strings smuggled into metadata.
        if line != canonical.encode():
            return False
    except (UnicodeError, ValueError, RecursionError):
        return False
    audit_rejection("mcp_stdio", code)
    return True
