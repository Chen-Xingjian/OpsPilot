"""Hybrid retrieval contracts against real PostgreSQL and controlled basis vectors.

The encoder is an explicit mathematical oracle. These tests prove authorization,
transaction and ranking integration boundaries, never trained-model quality.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, event, func, select, text

from app.auth.store import SessionStore, digest
from app.authz.service import AuthorizationService, AuthzError
from app.db import models as m
from app.db.migrate import current, migrate
from app.retrieval.config import DEFAULT_INDEX_ID
from app.retrieval.hybrid import (
    SEMANTIC_INDEX_ID,
    HybridRetrievalService,
    ingest_semantic,
    prepare_semantic,
)
from app.retrieval.ingest import ingest
from app.retrieval.lab import SOURCE, _seed_lab_sessions
from app.retrieval.service import RetrievalService, RetrievalUnavailable

AS_OF = datetime(2026, 10, 1, tzinfo=UTC)
BOUNDARY = datetime(2026, 9, 15, tzinfo=UTC)
QUERY = "the policy"
ARMS = {"lexical", "bm25", "semantic", "rrf"}


@dataclass
class BasisEncoder:
    """Give foreign-organization paragraphs the nearest vector deliberately."""

    calls: list[list[str]] = field(default_factory=list)
    before_encode: Callable[[], None] | None = None

    def encode(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.before_encode is not None:
            self.before_encode()
        return [
            [1.0, 0.0, *([0.0] * 382)]
            if value == QUERY or "syn-org-b" in value
            else [0.0, 1.0, *([0.0] * 382)]
            for value in texts
        ]


@dataclass
class HybridFixture:
    engine: Engine
    encoder: BasisEncoder
    service: HybridRetrievalService
    tokens: dict[tuple[str, str], str] = field(repr=False)

    def compare(
        self,
        *,
        organization: str = "syn-org-a",
        role: str = "service",
        region: str = "SG",
        as_of: datetime = AS_OF,
        limit: int = 10,
        order_id: str | None = None,
    ) -> dict[str, Any]:
        return self.service.compare(
            self.tokens[(organization, role)],
            QUERY,
            region,
            limit=limit,
            as_of=as_of,
            order_id=order_id,
        )


@pytest.fixture
def hybrid(db: Engine) -> HybridFixture:
    encoder = BasisEncoder()
    # Preparation is outside any database transaction and is not a model result.
    prepared = prepare_semantic(encoder, SOURCE)
    assert encoder.calls and all(len(batch) <= 16 for batch in encoder.calls)
    with db.begin() as connection:
        ingest(connection, SOURCE)
        tokens = _seed_lab_sessions(connection)
        result = ingest_semantic(connection, prepared)
        assert result["inserted"] == 84
    encoder.calls.clear()
    return HybridFixture(
        db,
        encoder,
        HybridRetrievalService(AuthorizationService(SessionStore(db)), encoder),
        tokens,
    )


def passage_keys(rows: list[dict[str, Any]]) -> set[tuple[str, int, str]]:
    return {
        (row["document_id"], row["version"], row["citation_location"]) for row in rows
    }


@pytest.mark.parametrize(
    ("organization", "role", "region", "expected_documents", "candidate_count"),
    [
        ("syn-org-a", "service", "SG", {1, 2, 3, 4, 5, 6}, 18),
        ("syn-org-a", "analyst", "SG", {5, 6}, 6),
        ("syn-org-b", "service", "SG", {1, 2, 3, 4, 5, 6}, 18),
        ("syn-org-a", "analyst", "MY", {7, 8, 9, 11}, 12),
        ("syn-org-a", "admin", "SG", set(), 0),
    ],
)
def test_every_arm_filters_role_organization_and_region_before_ranking(
    hybrid: HybridFixture,
    organization: str,
    role: str,
    region: str,
    expected_documents: set[int],
    candidate_count: int,
) -> None:
    result = hybrid.compare(organization=organization, role=role, region=region)
    assert set(result["arms"]) == ARMS
    assert result["candidate_count"] == candidate_count
    prefix = "syn-policy-" + organization[-1] + "-"
    expected = {prefix + f"{number:02}" for number in expected_documents}
    for rows in result["arms"].values():
        assert bool(rows) == bool(expected)
        assert len(rows) <= 10
        assert len(passage_keys(rows)) == len(rows)
        assert {row["document_id"] for row in rows} <= expected
        for row in rows:
            assert row["version"] == (
                2 if row["document_id"].endswith(("-01", "-02")) else 1
            )
            assert not {
                "embedding",
                "acl_roles",
                "org_id",
                "token_hash",
                "csrf_hash",
            } & set(row)
    # Authorized policy prose may mention another organization as a warning;
    # its provenance, not the incidental substring, determines its scope.
    for rows in result["arms"].values():
        assert all(row["source_path"].startswith("policies/" + prefix) for row in rows)


def test_small_authorized_corpus_is_identical_across_all_arms(
    hybrid: HybridFixture,
) -> None:
    result = hybrid.compare(role="analyst")
    expected = {
        (f"syn-policy-a-{document:02}", 1, f"P{paragraph:02}")
        for document in (5, 6)
        for paragraph in (1, 2, 3)
    }
    assert result["candidate_count"] == 6
    assert all(passage_keys(rows) == expected for rows in result["arms"].values())


@pytest.mark.parametrize(
    ("observed_at", "expected_version"),
    [(BOUNDARY - timedelta(seconds=1), 1), (BOUNDARY, 2)],
)
def test_policy_version_boundary_is_shared_by_every_arm(
    hybrid: HybridFixture, observed_at: datetime, expected_version: int
) -> None:
    result = hybrid.compare(as_of=observed_at)
    assert result["candidate_count"] == 18
    for rows in result["arms"].values():
        for row in rows:
            if row["document_id"] in {"syn-policy-a-01", "syn-policy-a-02"}:
                assert row["version"] == expected_version
    # Constant local basis vectors sort ties by passage identity: both versioned
    # documents must actually occur, rather than passing only by their absence.
    semantic = result["arms"]["semantic"]
    assert {"syn-policy-a-01", "syn-policy-a-02"} <= {
        row["document_id"] for row in semantic
    }


@pytest.mark.parametrize(
    ("role", "order_id", "status"),
    [
        ("service", "syn-order-000001", 404),
        ("service", "syn-order-000002", 404),
        ("service", "syn-order-999999", 404),
        ("analyst", "syn-order-000553", 403),
    ],
)
def test_denied_order_cannot_reach_query_encoder(
    hybrid: HybridFixture, role: str, order_id: str, status: int
) -> None:
    with pytest.raises(AuthzError) as caught:
        hybrid.compare(role=role, order_id=order_id)
    assert caught.value.status_code == status
    assert hybrid.encoder.calls == []


def test_unauthenticated_request_cannot_reach_query_encoder(
    hybrid: HybridFixture,
) -> None:
    with pytest.raises(AuthzError) as caught:
        hybrid.service.compare("invalid-token", QUERY, "SG")
    assert caught.value.status_code == 401
    assert hybrid.encoder.calls == []


def test_encoding_has_no_open_database_transaction(hybrid: HybridFixture) -> None:
    active: set[int] = set()

    def began(connection: Connection) -> None:
        active.add(id(connection))

    def ended(connection: Connection) -> None:
        active.discard(id(connection))

    def assert_released() -> None:
        assert not active, "Query encoding must not retain an authorization lock"

    event.listen(hybrid.engine, "begin", began)
    event.listen(hybrid.engine, "commit", ended)
    event.listen(hybrid.engine, "rollback", ended)
    hybrid.encoder.before_encode = assert_released
    try:
        assert hybrid.compare(role="analyst")["candidate_count"] == 6
        assert hybrid.encoder.calls == [[QUERY]]
    finally:
        event.remove(hybrid.engine, "begin", began)
        event.remove(hybrid.engine, "commit", ended)
        event.remove(hybrid.engine, "rollback", ended)


@pytest.mark.parametrize("change", ["revoke", "expire", "remove-membership"])
def test_authority_changed_during_encoding_is_rechecked(
    hybrid: HybridFixture, change: str
) -> None:
    token = hybrid.tokens[("syn-org-a", "service")]

    def revoke() -> None:
        with hybrid.engine.begin() as connection:
            session = (
                connection.execute(
                    select(m.sessions).where(m.sessions.c.token_hash == digest(token))
                )
                .mappings()
                .one()
            )
            if change == "remove-membership":
                connection.execute(
                    m.memberships.update()
                    .where(
                        m.memberships.c.user_id == session["user_id"],
                        m.memberships.c.org_id == session["org_id"],
                    )
                    .values(active=False)
                )
            else:
                values = (
                    {"revoked_at": func.clock_timestamp()}
                    if change == "revoke"
                    else {
                        "created_at": func.clock_timestamp() - timedelta(hours=2),
                        "expires_at": func.clock_timestamp() - timedelta(seconds=1),
                    }
                )
                connection.execute(
                    m.sessions.update()
                    .where(m.sessions.c.id == session["id"])
                    .values(**values)
                )

    hybrid.encoder.before_encode = revoke
    with pytest.raises(AuthzError) as caught:
        hybrid.compare()
    assert caught.value.status_code == 401
    assert hybrid.encoder.calls == [[QUERY]]


@pytest.mark.parametrize("damage", ["missing", "content-hash", "model"])
def test_missing_or_corrupted_semantic_data_fails_without_partial_arms(
    hybrid: HybridFixture, damage: str
) -> None:
    with hybrid.engine.begin() as connection:
        chosen = (
            (m.semantic_vectors.c.index_id == SEMANTIC_INDEX_ID)
            & (m.semantic_vectors.c.document_id == "syn-policy-a-05")
            & (m.semantic_vectors.c.version == 1)
            & (m.semantic_vectors.c.ordinal == 1)
        )
        if damage == "missing":
            connection.execute(m.semantic_vectors.delete().where(chosen))
        elif damage == "content-hash":
            connection.execute(
                m.semantic_vectors.update()
                .where(chosen)
                .values(content_sha256="0" * 64)
            )
        else:
            connection.execute(
                m.semantic_indexes.update()
                .where(m.semantic_indexes.c.id == SEMANTIC_INDEX_ID)
                .values(embedding_model="corrupted-model")
            )
    with pytest.raises(RetrievalUnavailable):
        hybrid.compare(role="analyst")


def test_foreign_semantic_corruption_cannot_change_authorized_results(
    hybrid: HybridFixture,
) -> None:
    before = hybrid.compare(role="analyst")
    with hybrid.engine.begin() as connection:
        connection.execute(
            m.semantic_vectors.update()
            .where(m.semantic_vectors.c.document_id == "syn-policy-b-05")
            .values(content_sha256="0" * 64)
        )
    after = hybrid.compare(role="analyst")
    assert before["arms"] == after["arms"]
    assert before["candidate_count"] == after["candidate_count"] == 6


def test_candidate_cap_fails_instead_of_silently_truncating(
    hybrid: HybridFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert hybrid.compare(role="analyst")["candidate_count"] == 6
    monkeypatch.setattr("app.retrieval.hybrid.MAX_CANDIDATES", 5)
    with pytest.raises(RetrievalUnavailable):
        hybrid.compare(role="analyst", limit=1)


def test_repeated_semantic_ingestion_preserves_the_lexical_index(
    hybrid: HybridFixture,
) -> None:
    baseline = RetrievalService(AuthorizationService(SessionStore(hybrid.engine)))
    token = hybrid.tokens[("syn-org-a", "analyst")]
    before = baseline.search(token, QUERY, "SG", limit=10, as_of=AS_OF)
    prepared = prepare_semantic(hybrid.encoder, SOURCE)
    with hybrid.engine.begin() as connection:
        result = ingest_semantic(connection, prepared)
        assert result == {"index_id": SEMANTIC_INDEX_ID, "inserted": 0, "unchanged": 84}
        assert (
            connection.scalar(select(func.count()).select_from(m.policy_chunks)) == 84
        )
        assert (
            connection.scalar(select(func.count()).select_from(m.semantic_vectors))
            == 84
        )
        assert connection.scalars(select(m.retrieval_indexes.c.id)).all() == [
            DEFAULT_INDEX_ID
        ]
    assert baseline.search(token, QUERY, "SG", limit=10, as_of=AS_OF) == before


@pytest.mark.parametrize(
    ("index_kind", "column", "replacement"),
    [
        ("lexical", "embedding_model", "drifted-word-model"),
        ("lexical", "chunker_version", "drifted-chunker"),
        ("lexical", "source_manifest_sha256", "0" * 64),
        ("semantic", "config_sha256", "0" * 64),
        ("semantic", "embedding_model", "drifted-semantic-model"),
        ("semantic", "source_manifest_sha256", "0" * 64),
    ],
)
def test_metadata_drift_blocks_both_comparison_and_reingestion(
    hybrid: HybridFixture, index_kind: str, column: str, replacement: str
) -> None:
    prepared = prepare_semantic(hybrid.encoder, SOURCE)
    table = m.retrieval_indexes if index_kind == "lexical" else m.semantic_indexes
    index_id = DEFAULT_INDEX_ID if index_kind == "lexical" else SEMANTIC_INDEX_ID
    with hybrid.engine.begin() as connection:
        connection.execute(
            table.update().where(table.c.id == index_id).values({column: replacement})
        )
    with pytest.raises(RetrievalUnavailable):
        hybrid.compare(role="analyst")
    with pytest.raises(RetrievalUnavailable), hybrid.engine.begin() as connection:
        ingest_semantic(connection, prepared)


def test_semantic_downgrade_retains_complete_working_lexical_baseline(
    hybrid: HybridFixture,
) -> None:
    baseline = RetrievalService(AuthorizationService(SessionStore(hybrid.engine)))
    token = hybrid.tokens[("syn-org-a", "analyst")]
    expected_passages = baseline.search(token, QUERY, "SG", limit=10, as_of=AS_OF)
    lexical_rows = select(m.policy_chunks).order_by(
        m.policy_chunks.c.index_id,
        m.policy_chunks.c.document_id,
        m.policy_chunks.c.version,
        m.policy_chunks.c.ordinal,
    )
    with hybrid.engine.connect() as connection:
        expected_chunks = connection.execute(lexical_rows).all()
        expected_indexes = connection.execute(select(m.retrieval_indexes)).all()
    url = hybrid.engine.url.render_as_string(hide_password=False)
    migrate(url, "0005_policy_retrieval", downgrade=True)
    with hybrid.engine.connect() as connection:
        assert current(connection) == "0005_policy_retrieval"
        assert connection.execute(lexical_rows).all() == expected_chunks
        assert connection.execute(select(m.retrieval_indexes)).all() == expected_indexes
        assert connection.scalar(text("SELECT to_regclass('semantic_vectors')")) is None
        assert connection.scalar(text("SELECT to_regclass('semantic_indexes')")) is None
    assert (
        baseline.search(token, QUERY, "SG", limit=10, as_of=AS_OF) == expected_passages
    )
    migrate(url)
    with hybrid.engine.connect() as connection:
        assert current(connection) == "0009_operational_metrics"
        assert connection.execute(lexical_rows).all() == expected_chunks
        assert (
            connection.scalar(select(func.count()).select_from(m.semantic_vectors)) == 0
        )
    # Recreating tables does not invent a published semantic index or its vectors.
    with pytest.raises(RetrievalUnavailable):
        hybrid.compare(role="analyst")
