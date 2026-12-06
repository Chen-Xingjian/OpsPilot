"""Real pgvector storage, provenance constraints and local migration recovery."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from app.db import models as m
from app.db.migrate import current, migrate


def vector(axis: int = 0) -> str:
    return json.dumps([float(position == axis) for position in range(256)])


@pytest.fixture
def chunk(db: Engine) -> dict[str, Any]:
    with db.begin() as connection:
        connection.execute(
            insert(m.retrieval_indexes).values(
                id="storage-test-index",
                config_sha256="c" * 64,
                embedding_model="independent-basis-vectors-v1",
                dimensions=256,
                chunker_version="independent-storage-fixture-v1",
                source_manifest_sha256="d" * 64,
                created_at=datetime(2026, 10, 16, tzinfo=UTC),
            )
        )
        policy = (
            connection.execute(
                select(m.policies).order_by(m.policies.c.document_id).limit(1)
            )
            .mappings()
            .one()
        )
    content = "A fixed independent storage contract passage."
    return {
        "index_id": "storage-test-index",
        "document_id": policy["document_id"],
        "version": policy["version"],
        "ordinal": 0,
        "content": content,
        "content_sha256": hashlib.sha256(content.encode()).hexdigest(),
        "source_sha256": policy["source_sha256"],
        "citation_location": "P01",
        "source_start_line": 3,
        "source_end_line": 4,
        "embedding": vector(),
    }


def test_pgvector_version_index_and_real_cosine_distance(
    db: Engine, chunk: dict[str, Any]
) -> None:
    with db.begin() as connection:
        assert (
            connection.execute(
                text("SELECT extversion FROM pg_extension WHERE extname='vector'")
            ).scalar_one()
            == "0.8.7"
        )
        index = connection.execute(
            text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE indexname='ix_policy_chunks_embedding_hnsw'"
            )
        ).scalar_one()
        assert "USING hnsw (embedding vector_cosine_ops)" in index
        connection.execute(
            insert(m.policy_chunks),
            [
                chunk,
                {
                    **chunk,
                    "ordinal": 1,
                    "citation_location": "P02",
                    "embedding": vector(1),
                },
            ],
        )
        rows = connection.execute(
            text(
                "SELECT ordinal, embedding <=> CAST(:query AS vector(256)) AS distance "
                "FROM policy_chunks ORDER BY distance, ordinal"
            ),
            {"query": vector()},
        ).all()
        assert [tuple(row) for row in rows] == [(0, 0.0), (1, 1.0)]
        saved = (
            connection.execute(
                select(m.policy_chunks).where(m.policy_chunks.c.ordinal == 0)
            )
            .mappings()
            .one()
        )
        assert saved["content_sha256"] == chunk["content_sha256"]
        assert saved["source_sha256"] == chunk["source_sha256"]
        assert saved["citation_location"] == "P01"
        assert saved["source_start_line"] == 3
        assert saved["source_end_line"] == 4


@pytest.mark.parametrize(
    "embedding",
    [
        "[" + ",".join(["1"] * 255) + "]",
        "[" + ",".join(["1"] * 257) + "]",
        "[" + ",".join(["0"] * 256) + "]",
        "[" + ",".join(["NaN"] + ["0"] * 255) + "]",
        "[" + ",".join(["Infinity"] + ["0"] * 255) + "]",
    ],
    ids=["too-short", "too-long", "zero-norm", "nan", "infinity"],
)
def test_invalid_vectors_fail_at_database_boundary(
    db: Engine, chunk: dict[str, Any], embedding: str
) -> None:
    with pytest.raises(DBAPIError), db.begin() as connection:
        connection.execute(
            insert(m.policy_chunks).values({**chunk, "embedding": embedding})
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"index_id": "missing-index"},
        {"document_id": "missing-policy"},
        {"ordinal": -1},
        {"content": ""},
        {"content": "x" * 8001},
        {"content_sha256": "bad-digest"},
        {"source_sha256": "e" * 64},
        {"citation_location": ""},
        {"source_start_line": 0},
        {"source_end_line": 2},
    ],
    ids=[
        "missing-index",
        "missing-policy",
        "negative-ordinal",
        "empty-content",
        "oversized-content",
        "content-digest",
        "source-digest",
        "empty-citation",
        "start-line",
        "end-line",
    ],
)
def test_invalid_provenance_cannot_be_stored(
    db: Engine, chunk: dict[str, Any], changes: dict[str, Any]
) -> None:
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(insert(m.policy_chunks).values({**chunk, **changes}))


def test_duplicate_chunk_identity_is_rejected(
    db: Engine, chunk: dict[str, Any]
) -> None:
    with db.begin() as connection:
        connection.execute(insert(m.policy_chunks).values(chunk))
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(insert(m.policy_chunks).values(chunk))


def test_wrong_index_dimensions_are_rejected(db: Engine, chunk: dict[str, Any]) -> None:
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(m.retrieval_indexes.update().values(dimensions=384))


def test_failed_retrieval_migration_rolls_back_new_objects(empty_db: Engine) -> None:
    url = empty_db.url.render_as_string(hide_password=False)
    migrate(url, "0004_auth_sessions")
    with empty_db.begin() as connection:
        connection.execute(text("CREATE TABLE policy_chunks (sentinel integer)"))
    with pytest.raises(ProgrammingError):
        migrate(url)
    with empty_db.connect() as connection:
        assert current(connection) == "0004_auth_sessions"
        assert (
            connection.execute(
                text("SELECT to_regclass('retrieval_indexes')")
            ).scalar_one()
            is None
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM pg_extension WHERE extname='vector'")
            ).scalar_one()
            == 0
        )


def test_existing_different_extension_version_fails_closed(empty_db: Engine) -> None:
    url = empty_db.url.render_as_string(hide_password=False)
    migrate(url, "0004_auth_sessions")
    with empty_db.begin() as connection:
        connection.execute(text("CREATE EXTENSION vector VERSION '0.8.7'"))
        # Fault-inject the catalog version in this disposable database. This
        # proves the gate, not compatibility with an actual older binary.
        connection.execute(
            text("UPDATE pg_extension SET extversion='0.8.6' WHERE extname='vector'")
        )
    with pytest.raises(DBAPIError, match="requires pgvector 0.8.7"):
        migrate(url)
    with empty_db.connect() as connection:
        assert current(connection) == "0004_auth_sessions"
        assert (
            connection.execute(
                text("SELECT extversion FROM pg_extension WHERE extname='vector'")
            ).scalar_one()
            == "0.8.6"
        )
        assert (
            connection.execute(
                text("SELECT to_regclass('retrieval_indexes')")
            ).scalar_one()
            is None
        )


def test_local_retrieval_downgrade_preserves_policy_versions(
    db: Engine, chunk: dict[str, Any]
) -> None:
    with db.begin() as connection:
        connection.execute(insert(m.policy_chunks).values(chunk))
        before = connection.execute(
            select(m.policies).order_by(m.policies.c.document_id, m.policies.c.version)
        ).all()
    url = db.url.render_as_string(hide_password=False)
    migrate(url, "0004_auth_sessions", downgrade=True)
    with db.connect() as connection:
        assert current(connection) == "0004_auth_sessions"
        assert (
            connection.execute(
                select(m.policies).order_by(
                    m.policies.c.document_id, m.policies.c.version
                )
            ).all()
            == before
        )
        assert (
            connection.execute(text("SELECT to_regclass('policy_chunks')")).scalar_one()
            is None
        )
    migrate(url)
    with db.connect() as connection:
        assert current(connection) == "0009_operational_metrics"
        assert (
            connection.execute(text("SELECT count(*) FROM policy_chunks")).scalar_one()
            == 0
        )
