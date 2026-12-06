# Local read-only MCP tool

This N16 adapter is a local Model Context Protocol (MCP) experiment. It exposes one domain lookup over standard input/output (stdio); it adds no HTTP service or main workflow orchestrator. LangGraph remains the workflow orchestrator, and confirmed simulated tickets use the separate transactional ticket service. MCP cannot create a ticket or authorize an action.

## Version and authority

The direct dependency is `mcp==2.3.0`, MIT licensed, pinned with its transitive dependencies in `uv.lock`. The real SDK client negotiates protocol `2026-07-28`; the host rejects a different negotiated revision. Python code uses SDK snake_case field names; JSON uses protocol aliases. Official sources checked 2026-10-28: [package and provenance](https://pypi.org/project/mcp/2.3.0/), [official Python SDK](https://github.com/modelcontextprotocol/python-sdk), [stdio specification](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio).

Only a trusted local host constructs `TrustedBinding(database_url, session_token, run_id)`. Credentials are excluded from its representation and never become tool arguments. The database guard accepts only loopback `127.0.0.1`, the explicit PostgreSQL/psycopg driver, and disposable `opspilot_n07_` database names, without connection query overrides. Both server startup and host helper reject production activation. The helper launches a fixed Python module with an explicit environment, no model-selected executable or endpoint, and no provider secrets or telemetry exporters. Do not deploy this adapter or treat local transport as authentication.

The strict input schema is exactly `{"order_id":"syn-order-000101"}`. Unknown tools, SQL/command fields and supplied actor, organization, session or run fields are rejected. Each call reuses `AuthorizationService.tool_order`, which rechecks the live session, active membership, workflow capability, originating session, organization and order owner in one transaction. Neither administrator capability nor protocol metadata removes ownership predicates. Cached results are disabled. A renewed session cannot reuse another session's run; an expired/revoked session cannot reuse a previous answer.

## Result and bounds

Discovery advertises only `lookup_order`, annotated read-only, non-destructive and closed-world. These hints describe behavior; application authorization enforces it. Success returns `contract_version=opspilot-mcp-order-v1` and only order `id`, `status`, `region`, `currency`, and decimal `amount` as a string. It carries no identity, database credential, private checkpoint or action confirmation.

Tool failures contain one fixed code: `INVALID_REQUEST`, `UNKNOWN_TOOL`, an existing domain denial (`UNAUTHENTICATED`, `FORBIDDEN`, `NOT_FOUND`), `TOOL_TIMEOUT` or `TOOL_UNAVAILABLE`. SDK protocol errors remain distinct from tool errors. Raw inputs and dependency exception details are not printed; stdout contains protocol messages only. This adapter does not configure an external trace exporter or make model calls.

Each valid read uses a fixed child process, capped at one active child, with a 1.5-second total tool deadline including queue wait/startup. Timeout/cancellation kills and reaps that child. The host also has a four-second protocol read timeout and SDK bounded shutdown. This is a local functional limit, not a latency benchmark. PostgreSQL can retain a lock until its independently bounded current statement notices disconnection: the existing service sets a two-second lock timeout and five-second statement timeout. The timeout test verifies authority lock release with a separate 2.5-second SQL deadline after the tool timeout, then a successful subsequent call. It does not claim instantaneous PostgreSQL lock release or remote cancellation guarantees.

## Reproduction

From the project root, `bash scripts/check-db.sh` includes the real MCP client/server process tests against an owned disposable PostgreSQL database and removes that database afterward. The focused test file is `backend/tests/database/test_mcp_stdio.py`; it requires the same disposable database fixture as the other integration tests. `backend/tests/unit/test_mcp_configuration.py` covers local activation and typed input rejection. Do not put real session tokens in copied shell commands, saved reports or committed configuration.

The protocol suite covers discovery and owned reads, same-organization/different-owner and cross-organization denial, unknown write tools, malformed/oversized arguments, fabricated identity fields, expired/revoked membership and session authority, new-session run denial, changed roles, a same-client call after revocation, actual row-lock timeout, bounded cleanup and recovery. Effect tables remain empty after the read-only discovery/call journey. These are local synthetic functional checks, not independent human review, production approval or a real identity-provider validation.


## N19 rejection diagnostics

The local host now retains allowlisted canonical rejection classifications through a bounded stderr filter while dependency logs and raw child text remain suppressed. Standard-output protocol traffic is unchanged. The filter caps forwarded events and drains bounded buffers; it never forwards raw arguments, names, tokens or parser diagnostics. These are process diagnostics, not a durable audit ledger or authenticated event provenance. See [security regression contract](security-regressions.md).
