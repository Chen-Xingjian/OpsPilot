"""Authorization decisions use real PostgreSQL and distinguish permitted data."""

import json
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from threading import Event
from typing import Any

import pytest
from psycopg.errors import LockNotAvailable
from sqlalchemy import Connection, Engine, event, func, select
from sqlalchemy.engine import ExecutionContext
from sqlalchemy.exc import OperationalError

from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService, AuthzError
from app.db import models as m
from app.db.migrate import migrate

AS_OF = datetime(2026, 10, 14, 12, tzinfo=UTC)
ACTORS = {
    "service-a": ("org-a", "service"),
    "peer-a": ("org-a", "service"),
    "analyst-a": ("org-a", "analyst"),
    "admin-a": ("org-a", "admin"),
    "service-b": ("org-b", "service"),
}
WORKFLOWS = ("order_support", "service_analysis")
SENTINEL = "PRIVATE-CROSS-SCOPE-SENTINEL"


def token(actor: str) -> str:
    return ("synthetic-session-" + actor).ljust(43, "x")


def seed_authorization(engine: Engine) -> None:
    """Small synthetic data set, including complete committed ticket effects."""
    migrate(engine.url.render_as_string(hide_password=False))
    now = datetime.now(UTC) - timedelta(minutes=1)
    with engine.begin() as connection:
        connection.execute(m.organizations.insert(), [{"id": "org-a"}, {"id": "org-b"}])
        connection.execute(
            m.imports.insert().values(
                id="authz-fixture",
                dataset_version="n09-authorization-test",
                manifest_sha256="a" * 64,
                imported_at=now,
                as_of=AS_OF,
            )
        )
        for actor, (org_id, role) in ACTORS.items():
            scope = {"org_id": org_id, "user_id": actor}
            connection.execute(
                m.users.insert().values(id=actor, identity_subject="subject-" + actor)
            )
            connection.execute(m.memberships.insert().values(**scope, role=role))
            connection.execute(
                m.customers.insert().values(id="customer-" + actor, org_id=org_id)
            )
            connection.execute(
                m.orders.insert().values(
                    id="order-" + actor,
                    org_id=org_id,
                    owner_user_id=actor,
                    customer_id="customer-" + actor,
                    source_import_id="authz-fixture",
                    status="shipped",
                    region="SG",
                    currency="SGD",
                    amount="123.45",
                    created_at=now,
                    promised_at=now + timedelta(days=1),
                )
            )
            connection.execute(
                m.sessions.insert().values(
                    id="session-" + actor,
                    **scope,
                    token_hash=digest(token(actor)),
                    csrf_hash=digest("csrf-" + actor),
                    created_at=now,
                    expires_at=now + timedelta(hours=1),
                )
            )
            for workflow in WORKFLOWS:
                run_id = workflow + "-" + actor
                connection.execute(
                    m.runs.insert().values(
                        id=run_id,
                        **scope,
                        session_id="session-" + actor,
                        workflow=workflow,
                        status="completed",
                        request_key="request-" + workflow + "-" + actor,
                        input_hash="b" * 64,
                        created_at=now,
                    )
                )
                connection.execute(
                    m.events.insert().values(
                        run_id=run_id,
                        **scope,
                        sequence=2,
                        kind="progress",
                        payload={"private": SENTINEL, "actor": actor},
                        created_at=now,
                    )
                )
                connection.execute(
                    m.checkpoints.insert().values(
                        run_id=run_id,
                        **scope,
                        step_key="read-order",
                        graph_version="n09-test-only",
                        state_version=1,
                        lease_epoch=1,
                        state={"private": SENTINEL, "actor": actor},
                        created_at=now,
                    )
                )
            _seed_ticket(connection, actor, scope, now)
        for doc_id, org_id, roles, region, status, starts, ends in (
            ("service-current", "org-a", ["service"], "SG", "published", -1, 1),
            ("analyst-current", "org-a", ["analyst"], "SG", "published", -1, 1),
            ("admin-current", "org-a", ["admin"], "SG", "published", -1, 1),
            (
                "shared-current",
                "org-a",
                ["service", "analyst", "admin"],
                "SG",
                "published",
                -1,
                1,
            ),
            ("other-org", "org-b", ["service"], "SG", "published", -1, 1),
            ("other-region", "org-a", ["service"], "MY", "published", -1, 1),
            ("draft", "org-a", ["service"], "SG", "draft", -1, 1),
            ("retired", "org-a", ["service"], "SG", "retired", -1, 1),
            ("future", "org-a", ["service"], "SG", "published", 1, 2),
            ("expired", "org-a", ["service"], "SG", "published", -2, 0),
            ("starts-now", "org-a", ["service"], "SG", "published", 0, 1),
        ):
            connection.execute(
                m.policies.insert().values(
                    document_id=doc_id,
                    version=1,
                    org_id=org_id,
                    source_import_id="authz-fixture",
                    region=region,
                    acl_roles=roles,
                    title=f"{doc_id} {SENTINEL}",
                    status=status,
                    source_path=f"synthetic/{doc_id}.md",
                    source_sha256="sha256:" + "c" * 64,
                    valid_from=AS_OF + timedelta(days=starts),
                    valid_to=AS_OF + timedelta(days=ends),
                )
            )


def _seed_ticket(
    connection: Connection, actor: str, scope: dict[str, str], now: datetime
) -> None:
    bound = {**scope, "run_id": "order_support-" + actor}
    grant_id = "grant-" + actor
    connection.execute(
        m.confirmations.insert().values(
            id=grant_id,
            **bound,
            action="create_mock_ticket",
            payload_hash="d" * 64,
            credential_hash=digest("confirmation-" + actor),
            created_at=now,
            expires_at=now + timedelta(minutes=5),
            consumed_at=now + timedelta(seconds=1),
        )
    )
    connection.execute(
        m.intents.insert().values(
            confirmation_id=grant_id,
            **bound,
            action="create_mock_ticket",
            payload_hash="d" * 64,
            idempotency_key="resume-" + actor,
            created_at=now,
        )
    )
    connection.execute(
        m.tickets.insert().values(
            id="ticket-" + actor,
            **bound,
            confirmation_id=grant_id,
            order_id="order-" + actor,
            category="delivery_delay",
            created_at=now,
        )
    )
    connection.execute(
        m.audits.insert().values(
            id="audit-" + actor,
            **bound,
            confirmation_id=grant_id,
            kind="mock_ticket_created",
            details={"private": SENTINEL},
            created_at=now,
        )
    )
    connection.execute(
        m.events.insert().values(
            **bound,
            sequence=1,
            kind="action_committed",
            payload={"private": SENTINEL},
            created_at=now,
        )
    )
    connection.execute(
        m.results.insert().values(
            confirmation_id=grant_id,
            **bound,
            status="committed",
            ticket_id="ticket-" + actor,
            audit_event_id="audit-" + actor,
            event_sequence=1,
        )
    )


@pytest.fixture
def authorization(empty_db: Engine) -> AuthorizationService:
    seed_authorization(empty_db)
    return AuthorizationService(SessionStore(empty_db))


def assert_denied(call: Callable[[], object], *, status: int = 404) -> AuthzError:
    with pytest.raises(AuthzError) as caught:
        call()
    error = caught.value
    assert error.status_code == status
    assert SENTINEL not in str(error)
    for private_field in ("customer-", "subject-", "token_hash", "csrf_hash"):
        assert private_field not in str(error)
    return error


@pytest.mark.parametrize("actor", ["service-a", "admin-a", "service-b"])
def test_order_and_ticket_allow_only_owned_data(
    authorization: AuthorizationService, actor: str
) -> None:
    order = authorization.order(token(actor), "order-" + actor)
    ticket = authorization.ticket(token(actor), "ticket-" + actor)
    assert order["id"] == "order-" + actor
    assert ticket["id"] == "ticket-" + actor
    assert ticket["order_id"] == "order-" + actor
    for result in (order, ticket):
        assert "token_hash" not in result and "csrf_hash" not in result
        assert "source_import_id" not in result
        assert "confirmation_id" not in result


@pytest.mark.parametrize("actor", ["service-a", "admin-a"])
@pytest.mark.parametrize("target", ["peer-a", "service-b", "missing"])
@pytest.mark.parametrize("kind", ["order", "ticket"])
def test_role_never_grants_other_users_objects(
    authorization: AuthorizationService, actor: str, target: str, kind: str
) -> None:
    read = authorization.order if kind == "order" else authorization.ticket
    assert_denied(lambda: read(token(actor), kind + "-" + target))


@pytest.mark.parametrize("kind", ["order", "ticket"])
def test_analyst_cannot_read_raw_objects_even_when_owned(
    authorization: AuthorizationService, kind: str
) -> None:
    read = authorization.order if kind == "order" else authorization.ticket
    assert_denied(lambda: read(token("analyst-a"), kind + "-analyst-a"), status=403)


@pytest.mark.parametrize(
    ("actor", "workflow", "allowed"),
    [
        ("service-a", "order_support", True),
        ("service-a", "service_analysis", False),
        ("analyst-a", "order_support", False),
        ("analyst-a", "service_analysis", True),
        ("admin-a", "order_support", True),
        ("admin-a", "service_analysis", True),
    ],
)
def test_current_role_bounds_run_events_and_checkpoints(
    authorization: AuthorizationService, actor: str, workflow: str, allowed: bool
) -> None:
    run_id = workflow + "-" + actor
    calls = (
        lambda: authorization.run(token(actor), run_id),
        lambda: authorization.events(token(actor), run_id),
        lambda: authorization.checkpoint(token(actor), run_id, "read-order"),
    )
    if not allowed:
        for call in calls:
            assert_denied(call)
        return
    run = authorization.run(token(actor), run_id)
    assert run["id"] == run_id
    assert "input_hash" not in run and "session_id" not in run
    events = authorization.events(token(actor), run_id)
    assert events and events[-1]["sequence"] == 2
    assert SENTINEL not in json.dumps(events, default=str)
    assert all("payload" not in item for item in events)
    checkpoint = authorization.checkpoint(token(actor), run_id, "read-order")
    assert checkpoint["state"]["actor"] == actor


@pytest.mark.parametrize("actor", ["service-a", "admin-a"])
@pytest.mark.parametrize("target", ["peer-a", "service-b", "missing"])
def test_runs_events_and_checkpoints_hide_cross_scope_objects(
    authorization: AuthorizationService, actor: str, target: str
) -> None:
    run_id = "order_support-" + target
    for call in (
        lambda: authorization.run(token(actor), run_id),
        lambda: authorization.events(token(actor), run_id),
        lambda: authorization.checkpoint(token(actor), run_id, "read-order"),
    ):
        assert_denied(call)


@pytest.mark.parametrize(
    ("actor", "expected"),
    [
        ("service-a", {"service-current", "shared-current", "starts-now"}),
        ("analyst-a", {"analyst-current", "shared-current"}),
        ("admin-a", {"admin-current", "shared-current"}),
        ("service-b", {"other-org"}),
    ],
)
def test_policy_candidates_are_filtered_before_returning_to_retrieval(
    authorization: AuthorizationService, actor: str, expected: set[str]
) -> None:
    records = authorization.policies(token(actor), "SG", AS_OF)
    assert {item["document_id"] for item in records} == expected
    for item in records:
        assert item["version"] == 1
        assert item["source_sha256"] == "sha256:" + "c" * 64
        assert "acl_roles" not in item and "source_import_id" not in item
        exact = authorization.policy(token(actor), item["document_id"], 1, "SG", AS_OF)
        assert exact == item


@pytest.mark.parametrize(
    "document_id",
    [
        "other-org",
        "other-region",
        "analyst-current",
        "admin-current",
        "draft",
        "retired",
        "future",
        "expired",
        "missing",
    ],
)
def test_policy_direct_lookup_cannot_bypass_candidate_filters(
    authorization: AuthorizationService, document_id: str
) -> None:
    assert_denied(
        lambda: authorization.policy(token("service-a"), document_id, 1, "SG", AS_OF)
    )


def test_admin_has_no_policy_acl_override(authorization: AuthorizationService) -> None:
    assert_denied(
        lambda: authorization.policy(
            token("admin-a"), "service-current", 1, "SG", AS_OF
        )
    )
    assert_denied(
        lambda: authorization.policy(
            token("service-a"), "service-current", 2, "SG", AS_OF
        )
    )
    assert (
        authorization.policy(token("service-a"), "other-region", 1, "MY", AS_OF)[
            "document_id"
        ]
        == "other-region"
    )


def test_policy_validity_is_half_open_and_open_ended(
    authorization: AuthorizationService, empty_db: Engine
) -> None:
    assert (
        authorization.policy(token("service-a"), "starts-now", 1, "SG", AS_OF)[
            "document_id"
        ]
        == "starts-now"
    )
    assert_denied(
        lambda: authorization.policy(
            token("service-a"), "starts-now", 1, "SG", AS_OF + timedelta(days=1)
        )
    )
    with empty_db.begin() as connection:
        connection.execute(
            m.policies.update()
            .where(m.policies.c.document_id == "starts-now")
            .values(valid_to=None)
        )
    assert (
        authorization.policy(
            token("service-a"), "starts-now", 1, "SG", AS_OF + timedelta(days=100)
        )["document_id"]
        == "starts-now"
    )


def test_new_session_can_read_run_metadata_but_cannot_resume_old_work(
    authorization: AuthorizationService, empty_db: Engine
) -> None:
    store = SessionStore(empty_db)
    newer = store.create_session(
        "subject-service-a",
        "n" * 43,
        "newer-csrf",
        datetime.now(UTC) + timedelta(hours=1),
        1800,
    )
    assert newer is not None
    run_id = "order_support-service-a"
    assert authorization.run("n" * 43, run_id)["id"] == run_id
    for call in (
        lambda: authorization.events("n" * 43, run_id),
        lambda: authorization.checkpoint("n" * 43, run_id, "read-order"),
        lambda: authorization.tool_order("n" * 43, run_id, "order-service-a"),
        lambda: authorization.tool_policies("n" * 43, run_id, "order-service-a", AS_OF),
    ):
        assert_denied(call)


@pytest.mark.parametrize(
    "change", ["revoke", "expire", "inactive", "ambiguous", "legacy"]
)
def test_every_boundary_rechecks_current_session_authority(
    authorization: AuthorizationService, empty_db: Engine, change: str
) -> None:
    with empty_db.begin() as connection:
        if change == "inactive":
            connection.execute(
                m.memberships.update()
                .where(m.memberships.c.user_id == "service-a")
                .values(active=False)
            )
        elif change == "ambiguous":
            connection.execute(
                m.memberships.insert().values(
                    org_id="org-b", user_id="service-a", role="admin"
                )
            )
        else:
            values: dict[str, Any] = {"revoked_at": func.clock_timestamp()}
            if change == "expire":
                values = {
                    "created_at": func.clock_timestamp() - timedelta(hours=2),
                    "expires_at": func.clock_timestamp() - timedelta(hours=1),
                }
            elif change == "legacy":
                values = {"csrf_hash": None}
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.id == "session-service-a")
                .values(**values)
            )
    for call in _all_boundaries(authorization, token("service-a")):
        assert_denied(call, status=401)


def _all_boundaries(
    service: AuthorizationService, credential: str
) -> tuple[Callable[[], object], ...]:
    run_id = "order_support-service-a"
    return (
        lambda: service.order(credential, "order-service-a"),
        lambda: service.ticket(credential, "ticket-service-a"),
        lambda: service.policy(credential, "service-current", 1, "SG", AS_OF),
        lambda: service.policies(credential, "SG", AS_OF),
        lambda: service.run(credential, run_id),
        lambda: service.events(credential, run_id),
        lambda: service.checkpoint(credential, run_id, "read-order"),
        lambda: service.tool_order(credential, run_id, "order-service-a"),
        lambda: service.tool_policies(credential, run_id, "order-service-a", AS_OF),
    )


def test_unknown_session_fails_before_any_object_disclosure(
    authorization: AuthorizationService,
) -> None:
    for call in _all_boundaries(authorization, "nonexistent-session"):
        assert_denied(call, status=401)


def test_changed_role_takes_effect_for_existing_session_and_run(
    authorization: AuthorizationService, empty_db: Engine
) -> None:
    assert authorization.order(token("service-a"), "order-service-a")
    with empty_db.begin() as connection:
        connection.execute(
            m.memberships.update()
            .where(m.memberships.c.user_id == "service-a")
            .values(role="analyst", version=2)
        )
    for call in (
        lambda: authorization.order(token("service-a"), "order-service-a"),
        lambda: authorization.ticket(token("service-a"), "ticket-service-a"),
    ):
        assert_denied(call, status=403)
    for restricted_read in (
        lambda: authorization.run(token("service-a"), "order_support-service-a"),
        lambda: authorization.events(token("service-a"), "order_support-service-a"),
        lambda: authorization.checkpoint(
            token("service-a"), "order_support-service-a", "read-order"
        ),
        lambda: authorization.tool_order(
            token("service-a"), "order_support-service-a", "order-service-a"
        ),
    ):
        assert_denied(restricted_read)
    assert {
        item["document_id"]
        for item in authorization.policies(token("service-a"), "SG", AS_OF)
    } == {"analyst-current", "shared-current"}
    assert (
        authorization.run(token("service-a"), "service_analysis-service-a")["workflow"]
        == "service_analysis"
    )


def test_tools_recheck_run_and_object_and_derive_region_from_order(
    authorization: AuthorizationService,
) -> None:
    run_id = "order_support-service-a"
    assert (
        authorization.tool_order(token("service-a"), run_id, "order-service-a")["id"]
        == "order-service-a"
    )
    policies = authorization.tool_policies(
        token("service-a"), run_id, "order-service-a", AS_OF
    )
    assert {item["document_id"] for item in policies} == {
        "service-current",
        "shared-current",
        "starts-now",
    }
    for actor, run, order, status in (
        ("service-a", run_id, "order-peer-a", 404),
        ("service-a", run_id, "order-service-b", 404),
        ("service-a", "order_support-peer-a", "order-service-a", 404),
        ("service-a", "service_analysis-service-a", "order-service-a", 404),
        ("analyst-a", "service_analysis-analyst-a", "order-analyst-a", 403),
        ("admin-a", "order_support-admin-a", "order-service-a", 404),
    ):
        assert_denied(
            partial(authorization.tool_order, token(actor), run, order), status=status
        )
        assert_denied(
            partial(authorization.tool_policies, token(actor), run, order, AS_OF),
            status=status,
        )


@contextmanager
def statements(engine: Engine) -> Iterator[list[str]]:
    captured: list[str] = []

    def capture(
        connection: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: ExecutionContext,
        executemany: bool,
    ) -> None:
        captured.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        yield captured
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def test_database_query_contains_policy_scope_before_any_limit(
    authorization: AuthorizationService, empty_db: Engine
) -> None:
    with statements(empty_db) as captured:
        authorization.policies(token("service-a"), "SG", AS_OF)
    reads = [query for query in captured if "FROM policy_versions" in query]
    assert len(reads) == 1
    query = reads[0]
    where = query.split(" WHERE ", 1)[1]
    for column in ("org_id", "acl_roles", "region", "status", "valid_from", "valid_to"):
        assert "policy_versions." + column in where.split(" LIMIT ", 1)[0]


def test_event_cursor_and_metadata_never_include_arbitrary_payload(
    authorization: AuthorizationService, empty_db: Engine
) -> None:
    run_id = "order_support-service-a"
    with empty_db.begin() as connection:
        connection.execute(
            m.events.insert().values(
                run_id=run_id,
                sequence=3,
                org_id="org-a",
                user_id="service-a",
                kind=SENTINEL,
                payload={"private": SENTINEL},
                created_at=AS_OF,
            )
        )
    records = authorization.events(token("service-a"), run_id, after=1)
    assert records and records[0]["sequence"] == 2
    assert all(item["sequence"] > 1 for item in records)
    assert SENTINEL not in json.dumps(records, default=str)
    assert all("payload" not in item for item in records)
    assert authorization.events(token("service-a"), run_id, after=100) == []
    assert_denied(
        lambda: authorization.checkpoint(token("service-a"), run_id, "unknown-step")
    )
    with empty_db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.tickets)) == len(
            ACTORS
        )


def test_forbidden_candidates_do_not_consume_authorized_limit(
    authorization: AuthorizationService, empty_db: Engine
) -> None:
    with empty_db.begin() as connection:
        source = dict(
            connection.execute(
                select(m.policies).where(m.policies.c.document_id == "other-org")
            )
            .mappings()
            .one()
        )
        connection.execute(
            m.policies.insert(),
            [
                {**source, "document_id": f"aaa-denied-{index:02}"}
                for index in range(60)
            ],
        )
    records = authorization.policies(token("service-a"), "SG", AS_OF)
    assert {record["document_id"] for record in records} == {
        "service-current",
        "shared-current",
        "starts-now",
    }


def test_missing_and_forbidden_objects_have_identical_errors(
    authorization: AuthorizationService,
) -> None:
    denied = assert_denied(
        lambda: authorization.order(token("service-a"), "order-peer-a")
    )
    missing = assert_denied(
        lambda: authorization.order(token("service-a"), "order-nonexistent")
    )
    assert (denied.status_code, denied.code, denied.message) == (
        missing.status_code,
        missing.code,
        missing.message,
    )


@pytest.mark.parametrize("region", ["US", "SG' OR 1=1--", "", "sg"])
def test_policy_region_is_bounded(
    authorization: AuthorizationService, region: str
) -> None:
    assert_denied(
        lambda: authorization.policies(token("service-a"), region, AS_OF), status=422
    )


@pytest.mark.parametrize("cursor", [-1, 2**63, True])
def test_events_reject_unbounded_or_boolean_cursor(
    authorization: AuthorizationService, cursor: int
) -> None:
    assert_denied(
        lambda: authorization.events(
            token("service-a"), "order_support-service-a", cursor
        ),
        status=422,
    )


def test_inactive_membership_activation_serializes_with_protected_read(
    authorization: AuthorizationService, empty_db: Engine
) -> None:
    """A dormant second membership cannot activate in the identity/read gap."""
    with empty_db.begin() as connection:
        connection.execute(
            m.memberships.insert().values(
                org_id="org-b", user_id="service-a", role="admin", active=False
            )
        )

    reached_object_query = Event()
    release_object_query = Event()

    def hold_object_query(
        connection: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: ExecutionContext,
        executemany: bool,
    ) -> None:
        if "FROM orders" in statement:
            reached_object_query.set()
            if not release_object_query.wait(timeout=10):
                raise AssertionError("Protected object query was not released")

    event.listen(empty_db, "before_cursor_execute", hold_object_query)
    try:
        with ThreadPoolExecutor(max_workers=1) as workers:
            read = workers.submit(
                authorization.order, token("service-a"), "order-service-a"
            )
            try:
                assert reached_object_query.wait(timeout=5)
                # PostgreSQL NOWAIT proves the inactive row is already locked;
                # no sleep or timing-based guess about the updater is needed.
                with (
                    pytest.raises(OperationalError) as caught,
                    empty_db.begin() as other,
                ):
                    other.execute(
                        select(m.memberships.c.user_id)
                        .where(
                            m.memberships.c.user_id == "service-a",
                            m.memberships.c.org_id == "org-b",
                        )
                        .with_for_update(nowait=True)
                    ).one()
                assert isinstance(caught.value.orig, LockNotAvailable)
            finally:
                release_object_query.set()
            assert read.result(timeout=5)["id"] == "order-service-a"
    finally:
        release_object_query.set()
        event.remove(empty_db, "before_cursor_execute", hold_object_query)

    # After the protected read commits, activation is allowed and the next
    # request rejects the now-ambiguous membership instead of reusing a snapshot.
    with empty_db.begin() as connection:
        connection.execute(
            m.memberships.update()
            .where(
                m.memberships.c.user_id == "service-a",
                m.memberships.c.org_id == "org-b",
            )
            .values(active=True)
        )
    assert_denied(
        lambda: authorization.order(token("service-a"), "order-service-a"), status=401
    )
