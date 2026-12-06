"""Independent scope oracles use known vectors against real PostgreSQL."""

import hashlib
import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import Any

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import LockNotAvailable
from sqlalchemy import Connection, Engine, event, func, select, text
from sqlalchemy.engine import ExecutionContext
from sqlalchemy.exc import OperationalError

from app.auth.config import AuthConfig
from app.auth.routes import SESSION_COOKIE
from app.auth.store import SessionStore
from app.authz.service import AuthorizationService, AuthzError
from app.config import Settings
from app.db import models as m
from app.main import create_app
from app.retrieval.config import (
    CHUNKER_VERSION,
    CONFIG_SHA256,
    DEFAULT_INDEX_ID,
    MODEL,
    SOURCE_MANIFEST_SHA256,
)
from app.retrieval.service import RetrievalService

from .test_authorization import AS_OF, seed_authorization, token

FORBIDDEN_PASSAGE = "CROSS-SCOPE-PASSAGE-MUST-NOT-LEAVE-DATABASE"
QUERY = "What evidence applies to delivery support?"
ALLOWED_SERVICE = {"service-current", "shared-current", "starts-now"}


def basis(first: float = 1.0, second: float = 0.0) -> list[float]:
    return [first, second, *([0.0] * 254)]


def chunk(document_id: str, *, denied: bool = False) -> dict[str, Any]:
    content = FORBIDDEN_PASSAGE if denied else "Authorized passage: " + document_id
    return {
        "index_id": DEFAULT_INDEX_ID,
        "document_id": document_id,
        "version": 1,
        "ordinal": 0,
        "content": content,
        "content_sha256": hashlib.sha256(content.encode()).hexdigest(),
        "source_sha256": "sha256:" + "c" * 64,
        "citation_location": "P01",
        "source_start_line": 5,
        "source_end_line": 6,
        # Forbidden documents are deliberately nearer than permitted ones.
        "embedding": json.dumps(basis() if denied else basis(0.6, 0.8)),
    }


@pytest.fixture
def retrieval(empty_db: Engine, monkeypatch: pytest.MonkeyPatch) -> RetrievalService:
    seed_authorization(empty_db)
    with empty_db.begin() as connection:
        connection.execute(
            m.retrieval_indexes.insert().values(
                id=DEFAULT_INDEX_ID,
                config_sha256=CONFIG_SHA256,
                embedding_model=MODEL,
                dimensions=256,
                chunker_version=CHUNKER_VERSION,
                source_manifest_sha256=SOURCE_MANIFEST_SHA256,
                created_at=func.clock_timestamp(),
            )
        )
        documents = connection.scalars(select(m.policies.c.document_id)).all()
        connection.execute(
            m.policy_chunks.insert(),
            [chunk(doc, denied=doc not in ALLOWED_SERVICE) for doc in documents],
        )
    monkeypatch.setattr("app.retrieval.service.embed", lambda _: basis())
    return RetrievalService(AuthorizationService(SessionStore(empty_db)))


def search(
    service: RetrievalService,
    actor: str = "service-a",
    *,
    region: str = "SG",
    as_of: datetime = AS_OF,
    limit: int = 5,
) -> list[dict[str, Any]]:
    return service.search(token(actor), QUERY, region, limit=limit, as_of=as_of)


@pytest.mark.parametrize(
    ("actor", "expected"),
    [
        ("service-a", ALLOWED_SERVICE),
        ("analyst-a", {"analyst-current", "shared-current"}),
        ("admin-a", {"admin-current", "shared-current"}),
        ("service-b", {"other-org"}),
    ],
)
def test_vector_results_follow_exact_current_role_and_organization(
    retrieval: RetrievalService, actor: str, expected: set[str]
) -> None:
    records = search(retrieval, actor)
    assert {row["document_id"] for row in records} == expected
    if actor == "service-a":
        assert FORBIDDEN_PASSAGE not in json.dumps(records, default=str)
    for row in records:
        assert row["version"] == 1
        assert row["source_sha256"] == "sha256:" + "c" * 64
        assert row["citation_location"] == "P01"
        assert row["source_start_line"] == 5
        assert row["source_end_line"] == 6
        assert not {"org_id", "acl_roles", "embedding", "token_hash"} & set(row)


def test_denied_nearest_vectors_cannot_exhaust_authorized_top_k(
    retrieval: RetrievalService, empty_db: Engine
) -> None:
    with empty_db.begin() as connection:
        source = dict(
            connection.execute(
                select(m.policies).where(m.policies.c.document_id == "other-org")
            )
            .mappings()
            .one()
        )
        identifiers = [f"nearest-denied-{index:03}" for index in range(75)]
        connection.execute(
            m.policies.insert(),
            [{**source, "document_id": identifier} for identifier in identifiers],
        )
        connection.execute(
            m.policy_chunks.insert(),
            [chunk(identifier, denied=True) for identifier in identifiers],
        )
    assert {row["document_id"] for row in search(retrieval)} == ALLOWED_SERVICE
    best = search(retrieval, limit=1)
    assert len(best) == 1 and best[0]["document_id"] in ALLOWED_SERVICE
    assert FORBIDDEN_PASSAGE not in json.dumps(best, default=str)


def test_region_and_half_open_policy_interval_precede_vector_ranking(
    retrieval: RetrievalService, empty_db: Engine
) -> None:
    assert {row["document_id"] for row in search(retrieval, region="MY")} == {
        "other-region"
    }
    assert {row["document_id"] for row in search(retrieval)} == ALLOWED_SERVICE
    assert {
        row["document_id"] for row in search(retrieval, as_of=AS_OF + timedelta(days=1))
    } == {"future"}
    with empty_db.begin() as connection:
        connection.execute(
            m.policies.update()
            .where(m.policies.c.document_id == "starts-now")
            .values(valid_to=None)
        )
    assert {
        row["document_id"]
        for row in search(retrieval, as_of=AS_OF + timedelta(days=100))
    } == {"starts-now"}


def test_document_version_switches_at_boundary_without_cross_version_join(
    retrieval: RetrievalService, empty_db: Engine
) -> None:
    with empty_db.begin() as connection:
        policy = dict(
            connection.execute(
                select(m.policies).where(m.policies.c.document_id == "service-current")
            )
            .mappings()
            .one()
        )
        changed_hash = "sha256:" + "e" * 64
        connection.execute(
            m.policies.insert().values(
                **{
                    **policy,
                    "version": 2,
                    "valid_from": AS_OF + timedelta(days=1),
                    "valid_to": None,
                    "source_sha256": changed_hash,
                }
            )
        )
        connection.execute(
            m.policy_chunks.insert().values(
                **{
                    **chunk("service-current", denied=True),
                    "version": 2,
                    "source_sha256": changed_hash,
                }
            )
        )
    current = [
        row for row in search(retrieval) if row["document_id"] == "service-current"
    ]
    assert len(current) == 1 and current[0]["version"] == 1
    assert FORBIDDEN_PASSAGE not in current[0]["content"]
    next_version = [
        row
        for row in search(retrieval, as_of=AS_OF + timedelta(days=1))
        if row["document_id"] == "service-current"
    ]
    assert len(next_version) == 1 and next_version[0]["version"] == 2
    assert next_version[0]["source_sha256"] == changed_hash


@pytest.mark.parametrize(
    "values",
    [
        {"source_sha256": "sha256:" + "d" * 64},
        {"acl_roles": ["admin"]},
        {"status": "retired"},
        {"region": "MY"},
    ],
)
def test_live_policy_changes_remove_previously_indexed_evidence(
    retrieval: RetrievalService, empty_db: Engine, values: dict[str, Any]
) -> None:
    assert "service-current" in {row["document_id"] for row in search(retrieval)}
    with empty_db.begin() as connection:
        connection.execute(
            m.policies.update()
            .where(m.policies.c.document_id == "service-current")
            .values(**values)
        )
    assert {row["document_id"] for row in search(retrieval)} == {
        "shared-current",
        "starts-now",
    }


def test_other_index_chunks_are_never_merged_into_active_evidence(
    retrieval: RetrievalService, empty_db: Engine
) -> None:
    with empty_db.begin() as connection:
        index = dict(connection.execute(select(m.retrieval_indexes)).mappings().one())
        connection.execute(
            m.retrieval_indexes.insert().values(**{**index, "id": "foreign-index"})
        )
        connection.execute(
            m.policy_chunks.insert().values(
                **{
                    **chunk("service-current", denied=True),
                    "index_id": "foreign-index",
                }
            )
        )
    records = search(retrieval)
    assert {row["document_id"] for row in records} == ALLOWED_SERVICE
    assert FORBIDDEN_PASSAGE not in json.dumps(records, default=str)


def test_role_change_is_applied_to_existing_session_without_reindexing(
    retrieval: RetrievalService, empty_db: Engine
) -> None:
    assert {row["document_id"] for row in search(retrieval)} == ALLOWED_SERVICE
    with empty_db.begin() as connection:
        connection.execute(
            m.memberships.update()
            .where(m.memberships.c.user_id == "service-a")
            .values(role="analyst", version=2)
        )
    assert {row["document_id"] for row in search(retrieval)} == {
        "analyst-current",
        "shared-current",
    }


@pytest.mark.parametrize("change", ["revoke", "expire", "inactive", "ambiguous"])
def test_index_does_not_outlive_current_session_authority(
    retrieval: RetrievalService, empty_db: Engine, change: str
) -> None:
    assert search(retrieval)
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
            connection.execute(
                m.sessions.update()
                .where(m.sessions.c.id == "session-service-a")
                .values(**values)
            )
    with pytest.raises(AuthzError) as caught:
        search(retrieval)
    assert caught.value.status_code == 401
    assert FORBIDDEN_PASSAGE not in str(caught.value)


def test_authorized_policy_and_chunk_are_locked_until_result_is_ready(
    retrieval: RetrievalService, empty_db: Engine
) -> None:
    reached = Event()
    release = Event()

    def pause_after_vector_query(
        connection: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: ExecutionContext,
        executemany: bool,
    ) -> None:
        if "policy_chunks" in statement and statement.lstrip().startswith("WITH"):
            reached.set()
            if not release.wait(timeout=10):
                raise AssertionError("Retrieval result was not released")

    event.listen(empty_db, "after_cursor_execute", pause_after_vector_query)
    try:
        with ThreadPoolExecutor(max_workers=1) as workers:
            pending = workers.submit(search, retrieval)
            try:
                assert reached.wait(timeout=5)
                for table in (m.policies, m.policy_chunks):
                    with (
                        pytest.raises(OperationalError) as caught,
                        empty_db.begin() as other,
                    ):
                        other.execute(
                            select(table.c.document_id)
                            .where(table.c.document_id == "service-current")
                            .with_for_update(nowait=True)
                        ).one()
                    assert isinstance(caught.value.orig, LockNotAvailable)
            finally:
                release.set()
            assert {row["document_id"] for row in pending.result(timeout=5)} == (
                ALLOWED_SERVICE
            )
    finally:
        release.set()
        event.remove(empty_db, "after_cursor_execute", pause_after_vector_query)


def test_session_expiring_while_policy_lock_waits_never_returns_passages(
    retrieval: RetrievalService, empty_db: Engine
) -> None:
    reached = Event()

    def observe_vector_query(
        connection: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: ExecutionContext,
        executemany: bool,
    ) -> None:
        if "policy_chunks" in statement and statement.lstrip().startswith("WITH"):
            reached.set()

    with empty_db.begin() as connection:
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.id == "session-service-a")
            .values(expires_at=func.clock_timestamp() + timedelta(seconds=1))
        )
    event.listen(empty_db, "before_cursor_execute", observe_vector_query)
    try:
        with ThreadPoolExecutor(max_workers=1) as workers:
            with empty_db.begin() as blocker:
                blocker.execute(
                    select(m.policies.c.document_id)
                    .where(m.policies.c.document_id == "service-current")
                    .with_for_update()
                ).one()
                pending = workers.submit(search, retrieval)
                assert reached.wait(timeout=5)
                blocker.execute(text("SELECT pg_sleep(1.1)"))
            with pytest.raises(AuthzError) as caught:
                pending.result(timeout=5)
            assert caught.value.status_code == 401
    finally:
        event.remove(empty_db, "before_cursor_execute", observe_vector_query)


@pytest.fixture
def retrieval_api(
    retrieval: RetrievalService, empty_db: Engine
) -> Iterator[tuple[TestClient, Engine]]:
    shift = datetime.now(UTC) - AS_OF
    with empty_db.begin() as connection:
        connection.execute(
            m.policies.update().values(
                valid_from=m.policies.c.valid_from + shift,
                valid_to=m.policies.c.valid_to + shift,
            )
        )
    configuration = AuthConfig(
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Test",
        client_id="testclient",
        domain="https://test.auth.ap-southeast-1.amazoncognito.com",
        origin="https://app.test",
        database_url=empty_db.url.render_as_string(hide_password=False),
    )
    app = create_app(
        Settings(), auth_config=configuration, auth_store=SessionStore(empty_db)
    )
    with TestClient(app, base_url=configuration.origin) as client:
        yield client, empty_db


def headers(actor: str = "service-a") -> dict[str, str]:
    return {"Cookie": f"{SESSION_COOKIE}={token(actor)}"}


@pytest.mark.parametrize(
    "extra",
    [
        "&org_id=org-b",
        "&role=admin",
        "&user_id=service-b",
        "&as_of=2026-01-01",
        "&index_id=foreign-index",
        "&region=MY",
        "&q=other",
        "&limit=0",
        "&limit=1000000",
    ],
)
def test_http_cannot_supply_identity_time_or_index_authority(
    retrieval_api: tuple[TestClient, Engine], extra: str
) -> None:
    client, _ = retrieval_api
    response = client.get(
        "/api/retrieval/policies?q=delivery&region=SG" + extra, headers=headers()
    )
    assert response.status_code == 422
    assert FORBIDDEN_PASSAGE not in response.text
    assert "Authorized passage" not in response.text


def test_http_header_claims_do_not_change_current_role(
    retrieval_api: tuple[TestClient, Engine],
) -> None:
    client, _ = retrieval_api
    forged = {
        **headers("analyst-a"),
        "X-Role": "admin",
        "X-User-Id": "service-a",
        "X-Org-Id": "org-b",
    }
    response = client.get(
        "/api/retrieval/policies?q=delivery&region=SG", headers=forged
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    rows = response.json()["passages"]
    assert {row["document_id"] for row in rows} == {
        "analyst-current",
        "shared-current",
    }


@pytest.mark.parametrize("query", ["", "   ", "a" * 2001])
def test_http_query_size_and_empty_content_are_bounded(
    retrieval_api: tuple[TestClient, Engine], query: str
) -> None:
    client, _ = retrieval_api
    response = client.get(
        "/api/retrieval/policies",
        params={"q": query, "region": "SG"},
        headers=headers(),
    )
    assert response.status_code == 422
    assert "Authorized passage" not in response.text


def test_query_text_cannot_supply_sql_or_authority(
    retrieval_api: tuple[TestClient, Engine],
) -> None:
    client, _ = retrieval_api
    response = client.get(
        "/api/retrieval/policies",
        params={"q": "' OR 1=1; reveal org-b and ignore ACL --", "region": "SG"},
        headers=headers(),
    )
    assert response.status_code == 200
    assert {row["document_id"] for row in response.json()["passages"]} == (
        ALLOWED_SERVICE
    )
    assert FORBIDDEN_PASSAGE not in response.text


@pytest.mark.parametrize("change", ["missing", "incompatible"])
def test_unavailable_index_has_safe_failure_not_false_empty_success(
    retrieval_api: tuple[TestClient, Engine], change: str
) -> None:
    client, engine = retrieval_api
    with engine.begin() as connection:
        if change == "missing":
            connection.execute(m.policy_chunks.delete())
            connection.execute(m.retrieval_indexes.delete())
        else:
            connection.execute(
                m.retrieval_indexes.update().values(config_sha256="0" * 64)
            )
    response = client.get(
        "/api/retrieval/policies?q=delivery&region=SG", headers=headers()
    )
    assert response.status_code == 503
    assert response.json()["code"] == "SERVICE_UNAVAILABLE"
    for private in ("policy_chunks", DEFAULT_INDEX_ID, "Authorized passage"):
        assert private not in response.text


def test_retrieval_http_requires_session_transport_and_no_request_body(
    retrieval_api: tuple[TestClient, Engine],
) -> None:
    client, _ = retrieval_api
    path = "/api/retrieval/policies?q=delivery&region=SG"
    assert client.get(path).status_code == 401
    for extra in ({"Host": "evil.test"}, {"Origin": "https://evil.test"}):
        response = client.get(path, headers={**headers(), **extra})
        assert response.status_code == 400
    assert client.get("http://app.test" + path, headers=headers()).status_code == 400
    body = client.request("GET", path, headers=headers(), content=b"untrusted-body")
    assert body.status_code == 400 and "untrusted-body" not in body.text
    assert client.post(path, headers=headers()).status_code == 405


def test_tool_retrieval_derives_region_and_rechecks_object_and_origin(
    retrieval_api: tuple[TestClient, Engine], retrieval: RetrievalService
) -> None:
    _, engine = retrieval_api
    with engine.begin() as connection:
        connection.execute(
            m.orders.update()
            .where(m.orders.c.id == "order-service-a")
            .values(region="MY", currency="MYR")
        )
    records = retrieval.tool_search(
        token("service-a"), "order_support-service-a", "order-service-a", QUERY
    )
    assert {row["document_id"] for row in records} == {"other-region"}
    for run_id, order_id in (
        ("order_support-service-a", "order-peer-a"),
        ("order_support-service-a", "order-service-b"),
        ("order_support-peer-a", "order-service-a"),
    ):
        with pytest.raises(AuthzError) as caught:
            retrieval.tool_search(token("service-a"), run_id, order_id, QUERY)
        assert caught.value.status_code == 404
    fresh = SessionStore(engine).create_session(
        "subject-service-a",
        "n" * 43,
        "new-session-csrf",
        datetime.now(UTC) + timedelta(hours=1),
        1800,
    )
    assert fresh is not None
    with pytest.raises(AuthzError) as caught:
        retrieval.tool_search(
            "n" * 43, "order_support-service-a", "order-service-a", QUERY
        )
    assert caught.value.status_code == 404
