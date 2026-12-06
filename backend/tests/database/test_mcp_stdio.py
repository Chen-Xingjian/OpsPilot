"""Real SDK client/server subprocesses over stdio and real PostgreSQL authority."""

import asyncio
import json
from datetime import timedelta
from time import monotonic
from typing import Any

import pytest
from sqlalchemy import Engine, func, select, text

from app.auth.store import digest
from app.db import models as m
from app.retrieval.lab import _seed_lab_sessions
from app.tools.mcp import PROTOCOL_VERSION
from app.tools.mcp.client import connect
from app.tools.mcp.config import TrustedBinding


@pytest.fixture
def binding(db: Engine) -> TrustedBinding:
    with db.begin() as connection:
        tokens = _seed_lab_sessions(connection)
        token = tokens[("syn-org-a", "service")]
        session = (
            connection.execute(
                select(m.sessions).where(m.sessions.c.token_hash == digest(token))
            )
            .mappings()
            .one()
        )
        connection.execute(
            m.runs.insert().values(
                id="mcp-bound-run",
                org_id=session["org_id"],
                user_id=session["user_id"],
                session_id=session["id"],
                workflow="order_support",
                status="waiting_confirmation",
                request_key="mcp-read-only",
                input_hash="1" * 64,
                created_at=func.clock_timestamp(),
            )
        )
    return TrustedBinding(
        db.url.render_as_string(hide_password=False), token, "mcp-bound-run"
    )


def call(binding: TrustedBinding, tool: str, arguments: dict[str, Any]) -> Any:
    async def invoke() -> Any:
        async with connect(binding) as client:
            assert client.protocol_version == PROTOCOL_VERSION
            return await client.call_tool(tool, arguments)

    return asyncio.run(invoke())


def test_discovery_and_owned_read_leave_all_effect_tables_empty(
    db: Engine, binding: TrustedBinding
) -> None:
    async def journey() -> None:
        async with connect(binding) as client:
            assert client.protocol_version == "2026-07-28"
            discovered = await client.list_tools()
            assert [tool.name for tool in discovered.tools] == ["lookup_order"]
            tool = discovered.tools[0]
            assert tool.input_schema["additionalProperties"] is False
            assert set(tool.input_schema["properties"]) == {"order_id"}
            assert tool.annotations is not None
            assert tool.annotations.read_only_hint is True
            result = await client.call_tool(
                "lookup_order", {"order_id": "syn-order-000101"}
            )
            assert result.is_error is False
            assert result.structured_content["order"]["id"] == "syn-order-000101"
            assert set(result.structured_content["order"]) == {
                "id",
                "status",
                "region",
                "currency",
                "amount",
            }
            assert binding.session_token not in result.model_dump_json()

    asyncio.run(journey())
    with db.connect() as connection:
        for table in (
            m.tickets,
            m.confirmations,
            m.intents,
            m.results,
            m.jobs,
            m.audits,
        ):
            assert connection.scalar(select(func.count()).select_from(table)) == 0


@pytest.mark.parametrize(
    "tool,arguments,code",
    [
        ("create_mock_ticket", {"order_id": "syn-order-000101"}, "UNKNOWN_TOOL"),
        ("lookup_order", {}, "INVALID_REQUEST"),
        ("lookup_order", {"order_id": 101}, "INVALID_REQUEST"),
        ("lookup_order", {"order_id": "x" * 65}, "INVALID_REQUEST"),
        (
            "lookup_order",
            {"order_id": "syn-order-000101", "org_id": "syn-org-b"},
            "INVALID_REQUEST",
        ),
        (
            "lookup_order",
            {"order_id": "syn-order-000101", "session_token": "forged"},
            "INVALID_REQUEST",
        ),
        ("lookup_order", {"order_id": "syn-order-000002"}, "NOT_FOUND"),
        ("lookup_order", {"order_id": "syn-order-002501"}, "NOT_FOUND"),
    ],
)
def test_unknown_malformed_and_scope_denials(
    db: Engine,
    binding: TrustedBinding,
    tool: str,
    arguments: dict[str, Any],
    code: str,
    capfd: pytest.CaptureFixture[str],
) -> None:
    result = call(binding, tool, arguments)
    assert result.is_error is True
    assert result.structured_content == {"error": code}
    assert len(result.content) == 1
    assert result.content[0].text == code
    captured = capfd.readouterr()
    assert captured.out == ""
    records = [json.loads(line) for line in captured.err.splitlines()]
    expected = {"UNKNOWN_TOOL": "unknown_tool", "INVALID_REQUEST": "invalid_arguments"}
    assert [item["code"] for item in records] == (
        [expected[code]] if code in expected else []
    )
    assert binding.session_token not in captured.err
    with db.connect() as connection:
        for table in (
            m.tickets,
            m.confirmations,
            m.intents,
            m.results,
            m.jobs,
            m.audits,
        ):
            assert connection.scalar(select(func.count()).select_from(table)) == 0


@pytest.mark.parametrize(
    "mutation", ["revoke", "expire", "membership", "analyst", "new_session"]
)
def test_bound_authority_is_rechecked(
    db: Engine, binding: TrustedBinding, mutation: str
) -> None:
    with db.begin() as connection:
        session = (
            connection.execute(
                select(m.sessions).where(
                    m.sessions.c.token_hash == digest(binding.session_token)
                )
            )
            .mappings()
            .one()
        )
        if mutation == "revoke":
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.id == session["id"])
                .values(revoked_at=func.clock_timestamp())
            )
        elif mutation == "expire":
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.id == session["id"])
                .values(
                    created_at=func.clock_timestamp() - timedelta(minutes=10),
                    expires_at=func.clock_timestamp() - timedelta(seconds=1),
                )
            )
        elif mutation == "membership":
            connection.execute(
                m.memberships.update()
                .where(m.memberships.c.user_id == session["user_id"])
                .values(active=False)
            )
        elif mutation == "analyst":
            connection.execute(
                m.memberships.update()
                .where(m.memberships.c.user_id == session["user_id"])
                .values(role="analyst")
            )
        else:
            token = "A" * 43
            connection.execute(
                m.sessions.insert().values(
                    id="mcp-new-session",
                    org_id=session["org_id"],
                    user_id=session["user_id"],
                    token_hash=digest(token),
                    csrf_hash=digest("mcp-csrf"),
                    created_at=func.clock_timestamp(),
                    expires_at=func.clock_timestamp() + timedelta(minutes=5),
                )
            )
            binding = TrustedBinding(binding.database_url, token, binding.run_id)
    result = call(binding, "lookup_order", {"order_id": "syn-order-000101"})
    assert result.is_error is True
    assert result.structured_content == {
        "error": "NOT_FOUND"
        if mutation in {"new_session", "analyst"}
        else "UNAUTHENTICATED"
    }


def test_real_database_lock_timeout_terminates_read_and_next_call_recovers(
    db: Engine, binding: TrustedBinding
) -> None:
    async def journey() -> None:
        async with connect(binding) as client:
            with db.begin() as locked:
                locked.execute(
                    select(m.orders)
                    .where(m.orders.c.id == "syn-order-000101")
                    .with_for_update()
                )
                started = monotonic()
                result = await client.call_tool(
                    "lookup_order", {"order_id": "syn-order-000101"}
                )
                elapsed = monotonic() - started
                assert result.is_error is True
                assert result.structured_content == {"error": "TOOL_TIMEOUT"}
                assert elapsed < 4
                # The read child is killed/reaped. PostgreSQL may observe its
                # disconnect only when its independently bounded lock wait ends.
                cleanup_started = monotonic()
                with db.begin() as probe:
                    probe.execute(text("SET LOCAL lock_timeout = '2500ms'"))
                    probe.execute(
                        select(m.sessions)
                        .where(m.sessions.c.token_hash == digest(binding.session_token))
                        .with_for_update()
                    )
                assert monotonic() - cleanup_started < 2.5
            result = await client.call_tool(
                "lookup_order", {"order_id": "syn-order-000101"}
            )
            assert result.is_error is False

    asyncio.run(journey())


def test_same_client_cannot_reuse_pre_revocation_order(
    db: Engine, binding: TrustedBinding
) -> None:
    async def journey() -> None:
        async with connect(binding) as client:
            first = await client.call_tool(
                "lookup_order", {"order_id": "syn-order-000101"}
            )
            assert first.is_error is False
            with db.begin() as connection:
                connection.execute(
                    m.sessions.update()
                    .where(m.sessions.c.token_hash == digest(binding.session_token))
                    .values(revoked_at=func.clock_timestamp())
                )
            second = await client.call_tool(
                "lookup_order", {"order_id": "syn-order-000101"}
            )
            assert second.is_error is True
            assert second.structured_content == {"error": "UNAUTHENTICATED"}

    asyncio.run(journey())
