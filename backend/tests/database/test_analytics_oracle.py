"""Cross-check actual restricted PostgreSQL metrics against independent enumeration."""

import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from sqlalchemy import Connection, Engine, select
from tests.data.n17_oracle import (
    comparison,
    enumerate_period,
    frozen_orders,
    hand_orders,
)

from app.analytics.contracts import MetricQuery
from app.analytics.local import local_reader
from app.analytics.service import AnalyticsService
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService
from app.db import models as m
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions

Record = dict[str, Any]


def _assert_period(actual: Record, expected: Record) -> None:
    for key in ("start", "end", "eligible_orders", "delayed_orders", "delay_rate"):
        assert actual[key] == expected[key], (key, actual[key], expected[key])
    assert len(actual["daily"]) == len(expected["daily"])
    for observed, oracle in zip(actual["daily"], expected["daily"], strict=True):
        for key in ("day", "eligible_orders", "delayed_orders", "delay_rate"):
            assert observed[key] == oracle[key], (key, observed[key], oracle[key])


def test_frozen_rows_match_restricted_metrics_across_all_scopes(db: Engine) -> None:
    """Eight scope/region comparisons, every daily bucket, independent source hash."""
    source = frozen_orders()
    with db.begin() as connection:
        ingest(connection, SOURCE)
        tokens = _seed_lab_sessions(connection)
    authorization = AuthorizationService(SessionStore(db))
    with local_reader(db) as reader:
        service = AnalyticsService(authorization, reader)
        for org in ("syn-org-a", "syn-org-b"):
            for region in ("SG", "MY"):
                for role in ("analyst", "service"):
                    token = tokens[(org, role)]
                    with db.connect() as connection:
                        actor = cast(
                            str,
                            connection.scalar(
                                select(m.sessions.c.user_id).where(
                                    m.sessions.c.token_hash == digest(token)
                                )
                            ),
                        )
                    expected = comparison(
                        source, org, region, actor if role == "service" else None
                    )
                    observed = service.metrics(
                        token,
                        MetricQuery(
                            region=region,
                            baseline_start="2026-09-01",
                            baseline_end="2026-09-08",
                            current_start="2026-09-08",
                            current_end="2026-09-15",
                        ),
                    )
                    for period in ("baseline", "current"):
                        _assert_period(observed[period], expected[period])
                    for key in (
                        "region",
                        "currency",
                        "scope",
                        "change_percentage_points",
                    ):
                        assert observed[key] == expected[key]
                    assert observed["identity"]["org_id"] == org
                    assert observed["identity"]["user_id"] == actor
                    assert observed["identity"]["role"] == role


def _manual_session(connection: Connection) -> str:
    actor = "n17-oracle-service"
    connection.execute(m.users.insert().values(id=actor))
    connection.execute(
        m.memberships.insert().values(user_id=actor, org_id="syn-org-a", role="service")
    )
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    connection.execute(
        m.sessions.insert().values(
            id="n17-oracle-session",
            org_id="syn-org-a",
            user_id=actor,
            token_hash=digest(token),
            csrf_hash=digest(secrets.token_urlsafe(32)),
            created_at=now,
            expires_at=now + timedelta(minutes=10),
        )
    )
    return token


def _insert_manual(connection: Connection, rows: list[Record]) -> None:
    """Add public hand cases only to a test-owned DB; frozen files stay untouched."""
    source_id = connection.scalar(select(m.imports.c.id))
    customers = {
        org: connection.scalar(
            select(m.customers.c.id).where(m.customers.c.org_id == org)
        )
        for org in ("syn-org-a", "syn-org-b")
    }
    for number, row in enumerate(rows):
        promised = datetime.fromisoformat(row["promised_at"])
        connection.execute(
            m.orders.insert().values(
                id=f"n17-oracle-{number:04d}",
                org_id=row["org_id"],
                owner_user_id=(
                    "n17-oracle-service"
                    if row["org_id"] == "syn-org-a"
                    else "syn-actor-b-01"
                ),
                customer_id=customers[row["org_id"]],
                source_import_id=source_id,
                status=row["status"],
                region=row["region"],
                currency=row["currency"],
                amount=Decimal("1.00"),
                created_at=promised - timedelta(hours=1),
                promised_at=promised,
                delivered_at=(
                    datetime.fromisoformat(row["delivered_at"])
                    if row["delivered_at"]
                    else None
                ),
                cancelled_at=(
                    promised + timedelta(minutes=1)
                    if row["status"] == "cancelled"
                    else None
                ),
            )
        )


@pytest.mark.parametrize(
    "half_up_tie", [False, True], ids=["original-one-of-four", "tie"]
)
def test_manual_boundaries_and_half_up_in_real_database(
    db: Engine, half_up_tie: bool
) -> None:
    rows = hand_orders()
    if half_up_tie:
        # Preserve all distractors, replacing only three on-time rows with 127.
        # Delayed 1/128 = 0.0078125 must round HALF_UP to 0.007813.
        original_on_time = rows[0]
        rows = [dict(original_on_time) for _ in range(127)] + rows[3:]
    with db.begin() as connection:
        ingest(connection, SOURCE)
        token = _manual_session(connection)
        _insert_manual(connection, rows)
    with local_reader(db) as reader:
        service = AnalyticsService(AuthorizationService(SessionStore(db)), reader)
        result = service.metrics(
            token,
            MetricQuery(
                region="SG",
                baseline_start="2026-09-02",
                baseline_end="2026-09-03",
                current_start="2026-09-03",
                current_end="2026-09-04",
            ),
        )
        for period, start, end in (
            ("baseline", "2026-09-02", "2026-09-03"),
            ("current", "2026-09-03", "2026-09-04"),
        ):
            _assert_period(
                result[period],
                enumerate_period(
                    rows, start=start, end=end, org="syn-org-a", region="SG"
                ),
            )
        assert result["baseline"]["eligible_orders"] == (128 if half_up_tie else 4)
        assert result["baseline"]["delayed_orders"] == 1
        assert result["baseline"]["delay_rate"] == (
            "0.007813" if half_up_tie else "0.250000"
        )
        assert result["change_percentage_points"] == (
            "99.218750" if half_up_tie else "75.000000"
        )
        # A zero denominator stays null, never a fabricated zero rate or delta.
        empty = service.metrics(
            token,
            MetricQuery(
                region="SG",
                baseline_start="2026-09-28",
                baseline_end="2026-09-29",
                current_start="2026-09-29",
                current_end="2026-09-30",
            ),
        )
        for period in ("baseline", "current"):
            assert empty[period]["eligible_orders"] == 0
            assert empty[period]["delayed_orders"] == 0
            assert empty[period]["delay_rate"] is None
            assert empty[period]["status"] == "no_data"
        assert empty["change_percentage_points"] is None
