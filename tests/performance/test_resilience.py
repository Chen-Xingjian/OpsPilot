"""Negative oracles for local fault provenance, authority and effect separation."""

import asyncio
import json
import socket
from typing import Any

import pytest
from sqlalchemy import create_engine

from app.answers.generation import BedrockGenerator, GenerationTimeout
from app.performance.resilience import (
    DeadlineRehearsal,
    _passages,
    cache_comparison,
    reservation_boundary,
)


@pytest.fixture(autouse=True)
def no_network_or_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("A focused resilience test attempted external execution")

    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(BedrockGenerator, "_command", deny)


def test_reservation_limit_has_local_audit_without_provider_call(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = reservation_boundary()
    assert result["status"] == "passed"
    assert result["reservation_sequence_usd"] == ["0.01000000", "0.02000000"]
    assert result["reserved_usd_after_rejection"] == "0.02000000"
    assert result["provider_calls"] == 0
    assert result["billing_alert"] == "not_run"
    assert result["hard_account_billing_cap"] is False
    captured = capsys.readouterr()
    rejection = json.loads(captured.err)
    assert rejection["event"] == "security_rejection"
    assert rejection["code"] == "budget_exhausted"
    assert captured.out == ""


def test_missing_reservation_enforcement_cannot_claim_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(BedrockGenerator, "_reserve_call", lambda _: None)
    assert reservation_boundary()["status"] == "failed"


def test_deadline_rehearsal_expires_real_timer_without_token_output() -> None:
    with pytest.raises(GenerationTimeout):
        asyncio.run(DeadlineRehearsal().generate({"question": "private sentinel"}))


def test_cancelling_deadline_rehearsal_does_not_return_a_draft() -> None:
    async def scenario() -> None:
        pending = asyncio.create_task(DeadlineRehearsal().generate({}))
        await asyncio.sleep(0)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending

    asyncio.run(scenario())


def test_recorded_passage_projection_excludes_raw_content_and_authority() -> None:
    result = _passages(
        [
            {
                "document_id": "synthetic-policy",
                "version": 2,
                "citation_location": "P01",
                "content_sha256": "a" * 64,
                "source_sha256": "b" * 64,
                "content": "private content sentinel",
                "token_hash": "private credential sentinel",
                "embedding": [1, 2, 3],
            }
        ]
    )
    assert set(result[0]) == {
        "document_id",
        "version",
        "citation_location",
        "content_sha256",
        "source_sha256",
    }
    assert "private" not in json.dumps(result)


def test_cache_exercise_refuses_unowned_database_before_connection() -> None:
    engine = create_engine("sqlite://")
    try:
        with pytest.raises(ValueError, match="Only explicit loopback"):
            cache_comparison(engine, "must-not-be-used")
    finally:
        engine.dispose()
