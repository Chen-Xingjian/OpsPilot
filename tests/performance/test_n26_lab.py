"""Harness tests catch dropped errors, false terminal success and unsafe outputs."""

import asyncio
import json
import ssl
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest

from app.performance import lab

ACTOR = lab.Actor(
    "syn-actor-a-01", "syn-order-000585", "2208.61", "secret-token", "secret-csrf"
)


def test_actor_secrets_are_not_repr() -> None:
    assert "secret" not in repr(ACTOR)


def test_fixed_plan_keeps_five_distinct_actors_and_delivered_development_orders() -> (
    None
):
    plan = lab.fixture_plan()
    assert len(plan) == 5
    assert len({item["user_id"] for item in plan}) == 5
    assert plan[0] == {
        "user_id": "syn-actor-a-01",
        "order_id": "syn-order-000585",
        "expected_amount": "2208.61",
    }


@pytest.mark.parametrize(
    "status,expected",
    [(429, "rate_limited"), (408, "timeout"), (504, "timeout"), (403, "failed")],
)
def test_failed_http_status_is_not_success(status: int, expected: str) -> None:
    sample: dict[str, Any] = {"http_calls": []}

    async def run() -> None:
        async with httpx.AsyncClient(
            base_url="https://127.0.0.1",
            transport=httpx.MockTransport(
                lambda _: httpx.Response(status, json={"code": "denied"})
            ),
        ) as client:
            await lab.read_sample(client, ACTOR, sample)

    asyncio.run(run())
    assert sample["outcome"] == expected
    assert sample["http_calls"][0]["status_code"] == status


def test_order_payload_must_match_fixture_not_only_status_code() -> None:
    sample: dict[str, Any] = {"http_calls": []}

    async def run() -> None:
        async with httpx.AsyncClient(
            base_url="https://127.0.0.1",
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "id": ACTOR.order_id,
                        "amount": "1.00",
                        "currency": "SGD",
                        "status": "delivered",
                    },
                )
            ),
        ) as client:
            await lab.read_sample(client, ACTOR, sample)

    asyncio.run(run())
    assert sample["outcome"] == "failed" and sample["business_oracle"] is False


@pytest.mark.parametrize(
    "state,outcome",
    [
        ("completed", "success"),
        ("waiting_confirmation", "failed"),
        ("failed", "failed"),
        ("cancelled", "cancelled"),
    ],
)
def test_agent_completion_includes_terminal_poll_and_never_counts_proposal_as_success(
    state: str, outcome: str
) -> None:
    sample: dict[str, Any] = {"sample_id": "test", "http_calls": []}

    def respond(request: httpx.Request) -> httpx.Response:
        return (
            httpx.Response(202, json={"run_id": "run-" + "a" * 32})
            if request.method == "POST"
            else httpx.Response(200, json={"status": state})
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            base_url="https://127.0.0.1", transport=httpx.MockTransport(respond)
        ) as client:
            await lab.agent_sample(client, ACTOR, sample)

    asyncio.run(run())
    assert sample["outcome"] == outcome
    assert len(sample["http_calls"]) == 2
    assert sample["final_state"] == state


def test_http_failure_retains_type_and_elapsed_without_secret_exception_text() -> None:
    calls: list[dict[str, Any]] = []

    def fail(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("secret-token")

    async def run() -> None:
        async with httpx.AsyncClient(
            base_url="https://127.0.0.1", transport=httpx.MockTransport(fail)
        ) as client:
            with pytest.raises(httpx.ConnectError):
                await lab.request(client, "GET", "/api/orders/example", calls)

    asyncio.run(run())
    assert calls[0]["failure_type"] == "ConnectError"
    assert calls[0]["duration_ms"] >= 0
    assert "secret-token" not in json.dumps(calls)


def test_workload_keeps_exception_timeout_and_success_in_fixed_denominator() -> None:
    result: dict[str, Any] = {}

    async def operation(
        client: httpx.AsyncClient, actor: lab.Actor, sample: dict[str, Any]
    ) -> None:
        await asyncio.sleep(0.001)
        index = int(sample["sample_id"].split("-")[-1])
        if index == 0:
            raise RuntimeError("secret-token")
        if index == 1:
            raise TimeoutError()
        sample["outcome"] = "success"

    asyncio.run(
        lab.workload(
            "https://127.0.0.1",
            ssl.create_default_context(),
            [ACTOR],
            count=6,
            concurrency=3,
            kind="read",
            phase="test",
            operation=operation,
            destination=result,
        )
    )
    assert len(result["samples"]) == 6
    assert result["observed_max_client_tasks"] == 3
    assert [item["outcome"] for item in result["samples"]] == [
        "failed",
        "timeout",
        "success",
        "success",
        "success",
        "success",
    ]
    assert "secret-token" not in json.dumps(result)
    assert result["summary"]["target_met"] is False


def test_phase_timeout_retains_cancelled_and_not_started_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lab, "PHASE_SECONDS", 0.01)
    result: dict[str, Any] = {}

    async def slow(
        client: httpx.AsyncClient, actor: lab.Actor, sample: dict[str, Any]
    ) -> None:
        await asyncio.sleep(1)

    asyncio.run(
        lab.workload(
            "https://127.0.0.1",
            ssl.create_default_context(),
            [ACTOR],
            count=6,
            concurrency=2,
            kind="read",
            phase="test",
            operation=slow,
            destination=result,
        )
    )
    outcomes = [item["outcome"] for item in result["samples"]]
    assert outcomes.count("cancelled") == 2 and outcomes.count("not_run") == 4
    assert result["phase_timeout"] is True and result["completed"] is False
    assert len(result["samples"]) == 6


def test_output_rejects_reuse_and_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lab, "ROOT", tmp_path)
    (tmp_path / "qa").mkdir()
    fresh = tmp_path / "qa/n26-performance-first"
    assert lab.output_directory(fresh) == fresh
    with pytest.raises(FileExistsError):
        lab.output_directory(fresh)
    linked = tmp_path / "qa/n26-performance-link"
    linked.symlink_to(fresh, target_is_directory=True)
    with pytest.raises(ValueError):
        lab.output_directory(linked)
    with pytest.raises(ValueError):
        lab.output_directory(tmp_path / "n26-performance-outside")


def test_write_new_preserves_previous_bytes(tmp_path: Path) -> None:
    path = tmp_path / "summary.json"
    lab.write_new(path, {"retained": True})
    previous = path.read_bytes()
    with pytest.raises(FileExistsError):
        lab.write_new(path, {"retained": False})
    assert path.read_bytes() == previous


def test_complete_execution_does_not_hide_bad_targets_or_dead_workers() -> None:
    report: dict[str, Any] = {
        "workloads": {
            name: {
                "completed": True,
                "summary": {"success_fraction": 1, "target_met": True},
            }
            for name in (
                "read_warmup",
                "read_measured",
                "agent_warmup",
                "agent_measured",
            )
        },
        "workers": [
            {"exit_code": 0, "running_before_shutdown": True, "stopped": True}
            for _ in range(5)
        ],
        "resilience": {"status": "passed"},
        "effects": {"tickets": 0, "confirmations": 0, "intents": 0},
    }
    assert lab.local_passed(report)
    report["workloads"]["read_measured"]["summary"]["target_met"] = False
    assert not lab.local_passed(report)
    report["workloads"]["read_measured"]["summary"]["target_met"] = True
    report["workers"][0]["running_before_shutdown"] = False
    assert not lab.local_passed(report)
    report["workers"][0]["running_before_shutdown"] = True
    report["effects"]["tickets"] = 1
    assert not lab.local_passed(report)


def test_missing_phases_cannot_be_success() -> None:
    assert not lab.local_passed({"status": "completed"})
