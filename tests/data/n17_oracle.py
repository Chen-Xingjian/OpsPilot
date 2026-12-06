"""Independent row enumeration for N17; never imports the production metric path."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "data/processed/n05"
CUTOFF = datetime(2026, 10, 1, tzinfo=UTC)
ORDERS_SHA256 = "eb6ee52eb3c7028440d91b4a9cf9295783d54cf61370366414f98415c5e756e1"
MANIFEST_SHA256 = "6c08045ddf707b64504a7f1bd1da817f0a45f0132fbb56bf4dcf17f3615856db"
SIX_PLACES = Decimal("0.000001")
CURRENCIES = {"SG": "SGD", "MY": "MYR"}
Record = dict[str, Any]


def frozen_orders() -> list[Record]:
    content = (SOURCE / "orders.jsonl").read_bytes()
    assert hashlib.sha256(content).hexdigest() == ORDERS_SHA256
    manifest_content = (SOURCE / "manifest.json").read_bytes()
    assert hashlib.sha256(manifest_content).hexdigest() == MANIFEST_SHA256
    manifest = json.loads(manifest_content)
    assert manifest["as_of"] == "2026-10-01T00:00:00Z"
    assert manifest["dataset_version"] == "synthetic-commerce-v1"
    assert manifest["hashes"]["orders.jsonl"] == "sha256:" + ORDERS_SHA256
    records = [json.loads(line) for line in content.splitlines()]
    assert len(records) == 5000
    return records


def hand_orders() -> list[Record]:
    original = ROOT / "tests/fixtures/n05/metric-hand-oracle.json"
    return list(json.loads(original.read_text())["orders"])


def rounded_rate(delayed: int, eligible: int) -> str | None:
    if eligible == 0:
        return None
    return str(
        (Decimal(delayed) / Decimal(eligible)).quantize(SIX_PLACES, ROUND_HALF_UP)
    )


def percentage_points(baseline: Record, current: Record) -> str | None:
    if not baseline["eligible_orders"] or not current["eligible_orders"]:
        return None
    difference = (
        Decimal(current["delayed_orders"]) / Decimal(current["eligible_orders"])
        - Decimal(baseline["delayed_orders"]) / Decimal(baseline["eligible_orders"])
    ) * Decimal(100)
    return str(difference.quantize(SIX_PLACES, ROUND_HALF_UP))


def enumerate_period(
    rows: list[Record],
    *,
    start: str,
    end: str,
    org: str,
    region: str,
    actor: str | None = None,
) -> Record:
    """Enumerate selected rows and bucket by promise; no stored metrics are read."""
    first, stop = date.fromisoformat(start), date.fromisoformat(end)
    daily: list[Record] = []
    day = first
    while day < stop:
        eligible = delayed = 0
        for row in rows:
            if (row["org_id"], row["region"], row["currency"]) != (
                org,
                region,
                CURRENCIES[region],
            ):
                continue
            if actor is not None and row.get("owner_actor_id") != actor:
                continue
            promised = datetime.fromisoformat(row["promised_at"]).astimezone(UTC)
            if (
                promised.date() != day
                or promised >= CUTOFF
                or row["status"] == "cancelled"
            ):
                continue
            delivered = row["delivered_at"]
            if delivered is not None and datetime.fromisoformat(delivered) >= CUTOFF:
                raise ValueError("A later event cannot prove this historical cutoff")
            eligible += 1
            delayed += int(
                delivered is None or datetime.fromisoformat(delivered) > promised
            )
        daily.append(
            {
                "day": day.isoformat(),
                "eligible_orders": eligible,
                "delayed_orders": delayed,
                "delay_rate": rounded_rate(delayed, eligible),
            }
        )
        day += timedelta(days=1)
    eligible = sum(row["eligible_orders"] for row in daily)
    delayed = sum(row["delayed_orders"] for row in daily)
    return {
        "start": start,
        "end": end,
        "eligible_orders": eligible,
        "delayed_orders": delayed,
        "delay_rate": rounded_rate(delayed, eligible),
        "daily": daily,
    }


def comparison(
    rows: list[Record], org: str, region: str, actor: str | None = None
) -> Record:
    baseline = enumerate_period(
        rows, start="2026-09-01", end="2026-09-08", org=org, region=region, actor=actor
    )
    current = enumerate_period(
        rows, start="2026-09-08", end="2026-09-15", org=org, region=region, actor=actor
    )
    return {
        "org_id": org,
        "region": region,
        "currency": CURRENCIES[region],
        "scope": "own_orders" if actor else "organization_aggregate",
        "actor_id": actor,
        "baseline": baseline,
        "current": current,
        "change_percentage_points": percentage_points(baseline, current),
    }
