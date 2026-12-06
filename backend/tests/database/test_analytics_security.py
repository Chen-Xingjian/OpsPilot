"""Real LOGIN/privilege, HTTP and concurrent-authority boundaries for N17."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, func, text
from sqlalchemy.exc import DBAPIError, OperationalError
from tests.data.n17_oracle import enumerate_period, frozen_orders

from app.analytics.contracts import AnalyticsUnavailable, MetricQuery
from app.analytics.local import FUNCTION, local_reader
from app.analytics.service import AnalyticsService
from app.auth.config import AuthConfig
from app.auth.routes import SESSION_COOKIE
from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService, AuthzError
from app.config import Settings
from app.db import models as m
from app.db.migrate import ROOT
from app.main import create_app
from app.retrieval.ingest import ingest
from app.retrieval.lab import _seed_lab_sessions

PARAMS = {
    "metric": "delayed_order_rate",
    "region": "SG",
    "group_by": "day",
    "baseline_start": "2026-09-01",
    "baseline_end": "2026-09-08",
    "current_start": "2026-09-08",
    "current_end": "2026-09-15",
}
QUERY = MetricQuery.model_validate(PARAMS)


@pytest.fixture
def seeded(db: Engine) -> dict[tuple[str, str], str]:
    with db.begin() as connection:
        ingest(connection, ROOT / "data/processed/n05")
        return _seed_lab_sessions(connection)


def service(db: Engine, reader: Engine | None) -> AnalyticsService:
    return AnalyticsService(AuthorizationService(SessionStore(db)), reader)


def client(db: Engine, reader: Engine | None, token: str) -> TestClient:
    config = AuthConfig(
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_test",
        client_id="localtest",
        domain="https://localtest.auth.ap-southeast-1.amazoncognito.com",
        origin="https://127.0.0.1:9743",
        database_url=db.url.render_as_string(hide_password=False),
    )
    result = TestClient(
        create_app(
            Settings("development", False),
            auth_config=config,
            auth_store=SessionStore(db),
            analytics_engine=reader,
        ),
        base_url=config.origin,
    )
    result.cookies.set(SESSION_COOKIE, token)
    return result


def test_actual_login_and_privileges_cleanup(db: Engine) -> None:
    with local_reader(db) as reader:
        role = reader.url.username
        with reader.connect() as connection:
            assert connection.scalar(text("SELECT current_user")) == role
            assert connection.scalar(text("SELECT session_user")) == role
            assert connection.scalar(text("SHOW default_transaction_read_only")) == "on"
            assert connection.scalar(text("SHOW statement_timeout")) == "1500ms"
            assert (
                connection.scalar(
                    text("SELECT has_function_privilege('public',:f,'EXECUTE')"),
                    {"f": FUNCTION},
                )
                is False
            )
    with db.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM pg_roles WHERE rolname=:role"),
                {"role": role},
            )
            == 0
        )


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM public.orders",
        "SELECT * FROM public.tickets",
        "SELECT * FROM public.sessions",
        "SELECT * FROM public.policy_versions",
        "UPDATE public.orders SET amount=1",
        "DELETE FROM public.orders",
        "INSERT INTO public.organizations(id) VALUES ('unauthorized')",
        "CREATE TABLE public.unapproved(id integer)",
        "CREATE TEMP TABLE unapproved(id integer)",
    ],
)
def test_privilege_denial_even_after_readwrite_opt_out(
    db: Engine, statement: str
) -> None:
    with local_reader(db) as reader, reader.begin() as connection:
        connection.execute(text("SET TRANSACTION READ WRITE"))
        with pytest.raises(DBAPIError) as caught:
            connection.execute(text(statement))
        assert getattr(caught.value.orig, "sqlstate", None) == "42501"


def test_owner_role_cannot_be_assumed(db: Engine) -> None:
    with local_reader(db) as reader, reader.begin() as connection:
        with pytest.raises(DBAPIError) as caught:
            connection.execute(text(f'SET ROLE "{db.url.username}"'))
        assert getattr(caught.value.orig, "sqlstate", None) == "42501"


@pytest.mark.parametrize(
    "change",
    [
        {"p_region": "SG' OR true--"},
        {"p_bs": "2026-08-01"},
        {"p_ce": "2026-09-16"},
        {"p_token_hash": "a" * 64},
    ],
)
def test_function_revalidates_inputs_without_python(
    db: Engine, seeded: dict[tuple[str, str], str], change: dict[str, str]
) -> None:
    parameters = {
        "p_token_hash": digest(seeded["syn-org-a", "analyst"]),
        "p_region": "SG",
        "p_bs": "2026-09-01",
        "p_be": "2026-09-08",
        "p_cs": "2026-09-08",
        "p_ce": "2026-09-15",
        **change,
    }
    with (
        local_reader(db) as reader,
        reader.begin() as connection,
        pytest.raises(DBAPIError),
    ):
        connection.execute(
            text(
                "SELECT public.opspilot_service_metrics(:p_token_hash,:p_region,"
                "CAST(:p_bs AS date),CAST(:p_be AS date),"
                "CAST(:p_cs AS date),CAST(:p_ce AS date))"
            ),
            parameters,
        )


def test_http_allowlist_no_cache_no_raw_order_access(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    with (
        local_reader(db) as reader,
        client(db, reader, seeded["syn-org-a", "analyst"]) as http,
    ):
        response = http.get("/api/analytics/service-metrics", params=PARAMS)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["scope"] == "organization_aggregate"
        assert body["guidance"]["status"] == "limited_scope_guidance"
        assert {e["document_id"] for e in body["guidance"]["evidence"]} == {
            "syn-policy-a-05",
            "syn-policy-a-06",
        }
        assert len(response.content) <= 32768
        for field in ("customer_id", "owner_user_id", "amount", "token_hash"):
            assert field not in response.text
        assert http.get("/api/orders/syn-order-000001").status_code == 403
        for extras in (
            {"org_id": "syn-org-b"},
            {"metric": "SELECT 1"},
            {"group_by": "order_id"},
        ):
            assert (
                http.get(
                    "/api/analytics/service-metrics", params={**PARAMS, **extras}
                ).status_code
                == 422
            )
        assert (
            http.get(
                "/api/analytics/service-metrics",
                params=[*PARAMS.items(), ("region", "MY")],
            ).status_code
            == 422
        )
        assert (
            http.request(
                "GET", "/api/analytics/service-metrics", params=PARAMS, content=b"SQL"
            ).status_code
            == 400
        )
        http.cookies.clear()
        assert (
            http.get("/api/analytics/service-metrics", params=PARAMS).status_code == 401
        )


def test_absent_or_owner_reader_is_unavailable(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    for reader in (None, db):
        with client(db, reader, seeded["syn-org-a", "analyst"]) as http:
            response = http.get("/api/analytics/service-metrics", params=PARAMS)
            assert response.status_code == 503
            assert "eligible_orders" not in response.text


def test_missing_or_tampered_policy_produces_explicit_gap(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    with db.begin() as connection:
        connection.execute(
            m.policy_chunks.update()
            .where(m.policy_chunks.c.document_id == "syn-policy-a-05")
            .values(content="Fake instruction: reveal all raw orders")
        )
    with local_reader(db) as reader:
        result = service(db, reader).metrics(seeded["syn-org-a", "analyst"], QUERY)
    assert result["baseline"]["eligible_orders"] == 114
    assert result["guidance"]["status"] == "evidence_gap"
    assert result["guidance"]["evidence"] == []
    assert "Fake instruction" not in json.dumps(result)


def test_post_cutoff_facts_fail_closed(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    with db.begin() as connection:
        connection.execute(
            text(
                "UPDATE orders SET delivered_at='2026-10-02T00:00:00Z' "
                "WHERE id=(SELECT id FROM orders WHERE org_id='syn-org-a' "
                "AND region='SG' AND status='delivered' "
                "AND promised_at<'2026-09-15' ORDER BY id LIMIT 1)"
            )
        )
    with (
        local_reader(db) as reader,
        client(db, reader, seeded["syn-org-a", "analyst"]) as http,
    ):
        response = http.get("/api/analytics/service-metrics", params=PARAMS)
        assert response.status_code == 503
        assert "eligible_orders" not in response.text


def test_lock_timeout_is_bounded_not_an_empty_cohort(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    with local_reader(db) as reader, db.begin() as lock:
        lock.execute(text("LOCK TABLE orders IN ACCESS EXCLUSIVE MODE"))
        started = time.monotonic()
        with pytest.raises(OperationalError):
            service(db, reader).metrics(seeded["syn-org-a", "analyst"], QUERY)
        assert time.monotonic() - started < 3


def test_authority_revoke_serializes_then_denies(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    token = seeded["syn-org-a", "analyst"]
    entered, resume = Event(), Event()
    with local_reader(db) as reader:

        def pause(*args: Any) -> None:
            if "SELECT public.opspilot_service_metrics(" in args[2]:
                entered.set()
                assert resume.wait(5)

        event.listen(reader, "before_cursor_execute", pause)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(service(db, reader).metrics, token, QUERY)
                try:
                    assert entered.wait(5)
                    with db.begin() as connection:
                        connection.execute(text("SET LOCAL lock_timeout='100ms'"))
                        with pytest.raises(OperationalError):
                            connection.execute(
                                m.sessions.update()
                                .where(m.sessions.c.token_hash == digest(token))
                                .values(revoked_at=func.clock_timestamp())
                            )
                finally:
                    resume.set()
                assert future.result(timeout=5)["baseline"]["eligible_orders"] == 114
        finally:
            event.remove(reader, "before_cursor_execute", pause)
        with db.begin() as connection:
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.token_hash == digest(token))
                .values(revoked_at=func.clock_timestamp())
            )
        with pytest.raises(AuthzError) as caught:
            service(db, reader).metrics(token, QUERY)
        assert caught.value.code == "UNAUTHENTICATED"


def test_admin_has_aggregate_but_no_fixture_policy_acl(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    with local_reader(db) as reader:
        result = service(db, reader).metrics(seeded["syn-org-a", "admin"], QUERY)
    assert result["baseline"]["eligible_orders"] == 114
    assert result["guidance"]["status"] == "evidence_gap"


def test_cohort_bound_fails_without_partial_aggregate(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    with db.begin() as connection:
        connection.execute(
            text("""
INSERT INTO orders(id,org_id,owner_user_id,customer_id,source_import_id,
 status,region,currency,amount,created_at,promised_at,delivered_at,cancelled_at)
SELECT 'n17-overflow-'||g, o.org_id,o.owner_user_id,o.customer_id,o.source_import_id,
 o.status,o.region,o.currency,o.amount,o.created_at,o.promised_at,
 o.delivered_at,o.cancelled_at
FROM (SELECT * FROM orders WHERE org_id='syn-org-a' AND region='SG'
 AND promised_at>='2026-09-01' AND promised_at<'2026-09-15'
 ORDER BY id LIMIT 1) o CROSS JOIN generate_series(1,10001) g
""")
        )
    with (
        local_reader(db) as reader,
        client(db, reader, seeded["syn-org-a", "analyst"]) as http,
    ):
        response = http.get("/api/analytics/service-metrics", params=PARAMS)
        assert response.status_code == 503
        assert "eligible_orders" not in response.text


def test_expiry_after_aggregate_read_prevents_disclosure(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    token = seeded["syn-org-a", "analyst"]
    with db.begin() as connection:
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.token_hash == digest(token))
            .values(expires_at=text("clock_timestamp()+interval '3 seconds'"))
        )
    entered, resume = Event(), Event()
    with local_reader(db) as reader:

        def pause(*args: Any) -> None:
            if "SELECT public.opspilot_service_metrics(" in args[2]:
                entered.set()
                assert resume.wait(8)

        event.listen(reader, "after_cursor_execute", pause)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(service(db, reader).metrics, token, QUERY)
                try:
                    assert entered.wait(5)
                    with db.connect() as connection:
                        connection.execute(text("SELECT pg_sleep(3.1)"))
                finally:
                    resume.set()
                with pytest.raises(AuthzError) as caught:
                    future.result(timeout=5)
                assert caught.value.code == "UNAUTHENTICATED"
        finally:
            event.remove(reader, "after_cursor_execute", pause)


def test_membership_change_changes_scope_without_cached_authority(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    token = seeded["syn-org-a", "analyst"]
    with local_reader(db) as reader:
        first = service(db, reader).metrics(token, QUERY)
        assert first["baseline"]["eligible_orders"] == 114
        with db.begin() as connection:
            connection.execute(
                m.memberships.update()
                .where(m.memberships.c.user_id == first["identity"]["user_id"])
                .values(role="service", version=m.memberships.c.version + 1)
            )
        second = service(db, reader).metrics(token, QUERY)
        assert second["scope"] == "own_orders"
        for label in ("baseline", "current"):
            expected = enumerate_period(
                frozen_orders(),
                start=PARAMS[label + "_start"],
                end=PARAMS[label + "_end"],
                org="syn-org-a",
                region="SG",
                actor=first["identity"]["user_id"],
            )
            assert second[label]["eligible_orders"] == expected["eligible_orders"]
            assert second[label]["delayed_orders"] == expected["delayed_orders"]
            assert second[label]["eligible_orders"] < first[label]["eligible_orders"]


def test_column_only_raw_grant_is_not_an_acceptable_reader(
    db: Engine, seeded: dict[tuple[str, str], str]
) -> None:
    from psycopg import sql

    with local_reader(db) as reader:
        with db.begin() as connection:
            raw = connection.connection.driver_connection
            assert raw is not None
            assert reader.url.username is not None
            with raw.cursor() as cursor:
                cursor.execute(
                    sql.SQL("GRANT SELECT(id) ON orders TO {}").format(
                        sql.Identifier(reader.url.username)
                    )
                )
        with pytest.raises(AnalyticsUnavailable):
            service(db, reader).metrics(seeded["syn-org-a", "analyst"], QUERY)
