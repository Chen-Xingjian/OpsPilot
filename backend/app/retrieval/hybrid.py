"""Bounded comparison over one current authorized policy snapshot.

The unchanged HTTP workbench remains lexical-only. This internal service exposes
explicit comparison arms; no model inference runs while authority locks are held.
"""

import hashlib
import json
import math
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, cast

from sqlalchemy import Connection, func, select, text
from sqlalchemy.dialects.postgresql import insert

from app.authz.service import AuthorizationService, AuthzError
from app.db import models as m
from app.retrieval.config import (
    CHUNKER_VERSION,
    DEFAULT_INDEX_ID,
    SOURCE_MANIFEST_SHA256,
)
from app.retrieval.config import (
    CONFIG_SHA256 as BASE_CONFIG_SHA256,
)
from app.retrieval.config import MODEL as LEXICAL_MODEL
from app.retrieval.embedding import embed, vector_literal
from app.retrieval.ingest import load_chunks
from app.retrieval.ranking import bm25, reciprocal_rank_fusion
from app.retrieval.semantic import CONFIG_SHA256 as MODEL_CONFIG_SHA256
from app.retrieval.semantic import DIMENSIONS, MODEL_ID
from app.retrieval.service import RetrievalUnavailable

MAX_CANDIDATES = 512
INDEX_CONFIG = {
    "model_config_sha256": MODEL_CONFIG_SHA256,
    "base_config_sha256": BASE_CONFIG_SHA256,
    "base_index_id": DEFAULT_INDEX_ID,
}
INDEX_CONFIG_SHA256 = hashlib.sha256(
    json.dumps(INDEX_CONFIG, sort_keys=True, separators=(",", ":")).encode()
).hexdigest()
SEMANTIC_INDEX_ID = "n13-" + INDEX_CONFIG_SHA256[:48]
RANKING_CONFIG = {
    "bm25_k1": 1.2,
    "bm25_b": 0.75,
    "rrf_constant": 60,
    "max_candidates": MAX_CANDIDATES,
    "branch_depth": "all_eligible_up_to_limit",
    "tokenizer": "ascii-lowercase-words-v1",
    "ties": "document_version_ordinal_ascending",
}


class Encoder(Protocol):
    def encode(self, texts: list[str]) -> list[list[float]]: ...


def _literal(vector: list[float]) -> str:
    if (
        len(vector) != DIMENSIONS
        or any(not math.isfinite(x) for x in vector)
        or not any(vector)
    ):
        raise RetrievalUnavailable("Invalid semantic vector")
    return "[" + ",".join(format(x, ".9g") for x in vector) + "]"


def prepare_semantic(encoder: Encoder, directory: Path) -> list[dict[str, Any]]:
    """Encode frozen public sources before opening an ingestion transaction."""
    chunks = load_chunks(directory)
    prepared = []
    for start in range(0, len(chunks), 16):
        batch = chunks[start : start + 16]
        vectors = encoder.encode([c["content"] for c in batch])
        if len(vectors) != len(batch):
            raise RetrievalUnavailable("Semantic encoder returned an incomplete batch")
        for chunk, vector in zip(batch, vectors, strict=True):
            prepared.append(
                {
                    "index_id": SEMANTIC_INDEX_ID,
                    "base_index_id": DEFAULT_INDEX_ID,
                    "document_id": chunk["document_id"],
                    "version": chunk["version"],
                    "ordinal": chunk["ordinal"],
                    "content_sha256": chunk["content_sha256"],
                    "embedding": _literal(vector),
                }
            )
    return prepared


def _check_base_index(connection: Connection) -> None:
    row = (
        connection.execute(
            select(m.retrieval_indexes)
            .where(m.retrieval_indexes.c.id == DEFAULT_INDEX_ID)
            .with_for_update(read=True)
        )
        .mappings()
        .one_or_none()
    )
    expected = {
        "config_sha256": BASE_CONFIG_SHA256,
        "embedding_model": LEXICAL_MODEL,
        "dimensions": 256,
        "chunker_version": CHUNKER_VERSION,
        "source_manifest_sha256": SOURCE_MANIFEST_SHA256,
    }
    if row is None or any(row[key] != value for key, value in expected.items()):
        raise RetrievalUnavailable("Missing or changed lexical source index")


def ingest_semantic(
    connection: Connection, prepared: list[dict[str, Any]]
) -> dict[str, Any]:
    """Atomically publish a complete immutable semantic index; no encoding here."""
    if not connection.in_transaction():
        raise ValueError("Semantic ingestion requires a caller-owned transaction")
    connection.execute(text("SET LOCAL statement_timeout = '5s'"))
    connection.execute(text("SET LOCAL lock_timeout = '2s'"))
    connection.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": int(INDEX_CONFIG_SHA256[:15], 16)},
    )
    _check_base_index(connection)
    c = m.policy_chunks
    sources = {
        (r["document_id"], r["version"], r["ordinal"]): r["content_sha256"]
        for r in connection.execute(
            select(c).where(c.c.index_id == DEFAULT_INDEX_ID).with_for_update(read=True)
        ).mappings()
    }
    keys = [(r["document_id"], r["version"], r["ordinal"]) for r in prepared]
    if not sources or len(keys) != len(set(keys)) or set(keys) != set(sources):
        raise RetrievalUnavailable("Incomplete or duplicate semantic ingestion")
    expected_fields = {
        "index_id",
        "base_index_id",
        "document_id",
        "version",
        "ordinal",
        "content_sha256",
        "embedding",
    }
    for row, key in zip(prepared, keys, strict=True):
        if (
            set(row) != expected_fields
            or row["index_id"] != SEMANTIC_INDEX_ID
            or row["base_index_id"] != DEFAULT_INDEX_ID
            or row["content_sha256"] != sources[key]
        ):
            raise RetrievalUnavailable("Semantic source/configuration mismatch")
        _literal(json.loads(row["embedding"]))
    index = {
        "id": SEMANTIC_INDEX_ID,
        "base_index_id": DEFAULT_INDEX_ID,
        "config_sha256": INDEX_CONFIG_SHA256,
        "embedding_model": MODEL_ID,
        "dimensions": DIMENSIONS,
        "source_manifest_sha256": SOURCE_MANIFEST_SHA256,
    }
    connection.execute(
        insert(m.semantic_indexes)
        .values(**index, created_at=func.clock_timestamp())
        .on_conflict_do_nothing(index_elements=["id"])
    )
    stored = (
        connection.execute(
            select(m.semantic_indexes)
            .where(m.semantic_indexes.c.id == SEMANTIC_INDEX_ID)
            .with_for_update()
        )
        .mappings()
        .one()
    )
    if any(stored[k] != v for k, v in index.items()):
        raise RetrievalUnavailable("Semantic index identity mismatch")
    v = m.semantic_vectors
    existing = {
        (r["document_id"], r["version"], r["ordinal"]): r
        for r in connection.execute(
            select(v).where(v.c.index_id == SEMANTIC_INDEX_ID).with_for_update()
        ).mappings()
    }
    if not set(existing) <= set(keys):
        raise RetrievalUnavailable("Unexpected semantic vectors")
    added = 0
    for row, key in zip(prepared, keys, strict=True):
        prior = existing.get(key)
        if prior is None:
            connection.execute(v.insert(), row)
            added += 1
        else:
            if any(prior[k] != value for k, value in row.items() if k != "embedding"):
                raise RetrievalUnavailable("Stored semantic source drift")
            distance = connection.scalar(
                select(v.c.embedding.op("<->")(text("CAST(:value AS vector)"))).where(
                    v.c.index_id == SEMANTIC_INDEX_ID,
                    v.c.document_id == row["document_id"],
                    v.c.version == row["version"],
                    v.c.ordinal == row["ordinal"],
                ),
                {"value": row["embedding"]},
            )
            if distance != 0:
                raise RetrievalUnavailable("Stored semantic vector drift")
    return {
        "index_id": SEMANTIC_INDEX_ID,
        "inserted": added,
        "unchanged": len(prepared) - added,
    }


class HybridRetrievalService:
    def __init__(self, authorization: AuthorizationService, encoder: Encoder) -> None:
        self.authorization = authorization
        self.encoder = encoder

    def compare(
        self,
        token: str,
        query: str,
        region: str,
        *,
        limit: int = 5,
        as_of: datetime | None = None,
        order_id: str | None = None,
    ) -> dict[str, Any]:
        """as_of is trusted offline rehearsal time, never public request authority."""
        if (
            not query.strip()
            or len(query) > 2000
            or type(limit) is not int
            or not 1 <= limit <= 10
        ):
            raise AuthzError(422, "INVALID_REQUEST")
        # Validate before spending model resources, release all DB locks, then
        # validate again after inference. Revocation during encode must win.
        with self.authorization._transaction(token) as (connection, identity):
            if order_id is not None:
                order = self.authorization._order(connection, identity, order_id)
                if order["region"] != region:
                    raise AuthzError(422, "INVALID_REQUEST")
            preflight_time = as_of or cast(
                datetime, connection.scalar(select(func.clock_timestamp()))
            )
            self.authorization._policy_scope(identity, region, preflight_time)
        started = time.perf_counter()
        encoded = self.encoder.encode([query])
        if len(encoded) != 1:
            raise RetrievalUnavailable(
                "Semantic encoder returned an invalid query batch"
            )
        semantic_query = _literal(encoded[0])
        encoding_ms = (time.perf_counter() - started) * 1000
        lexical_query = vector_literal(embed(query))
        with self.authorization._transaction(token) as (connection, identity):
            if order_id is not None:
                order = self.authorization._order(connection, identity, order_id)
                if order["region"] != region:
                    raise AuthzError(422, "INVALID_REQUEST")
            observed = as_of or cast(
                datetime, connection.scalar(select(func.clock_timestamp()))
            )
            scope = self.authorization._policy_scope(identity, region, observed)
            # Ingestion locks the lexical index before the semantic index too.
            _check_base_index(connection)
            index = (
                connection.execute(
                    select(m.semantic_indexes)
                    .where(m.semantic_indexes.c.id == SEMANTIC_INDEX_ID)
                    .with_for_update(read=True)
                )
                .mappings()
                .one_or_none()
            )
            expected_index = {
                "config_sha256": INDEX_CONFIG_SHA256,
                "base_index_id": DEFAULT_INDEX_ID,
                "embedding_model": MODEL_ID,
                "dimensions": DIMENSIONS,
                "source_manifest_sha256": SOURCE_MANIFEST_SHA256,
            }
            if index is None or any(
                index[k] != value for k, value in expected_index.items()
            ):
                raise RetrievalUnavailable("Missing compatible semantic index")
            c, p, v = m.policy_chunks, m.policies, m.semantic_vectors
            eligible = (
                select(
                    *[col for col in c.c if col.name != "embedding"],
                    p.c.title,
                    p.c.source_path,
                    p.c.valid_from,
                    p.c.valid_to,
                    p.c.region,
                    c.c.embedding.label("lexical_embedding"),
                )
                .select_from(
                    c.join(
                        p,
                        (c.c.document_id == p.c.document_id)
                        & (c.c.version == p.c.version),
                    )
                )
                .where(
                    *scope,
                    c.c.index_id == DEFAULT_INDEX_ID,
                    c.c.source_sha256 == p.c.source_sha256,
                )
                .with_for_update(read=True, of=[c, p])
                .cte("authorized_candidates")
                .prefix_with("MATERIALIZED")
            )
            statement = (
                select(
                    *[col for col in eligible.c if col.name != "lexical_embedding"],
                    v.c.content_sha256.label("semantic_content_sha256"),
                    v.c.embedding.op("<=>")(text("CAST(:semantic AS vector)")).label(
                        "semantic_distance"
                    ),
                    eligible.c.lexical_embedding.op("<=>")(
                        text("CAST(:lexical AS vector)")
                    ).label("lexical_distance"),
                )
                .select_from(
                    eligible.outerjoin(
                        v,
                        (v.c.index_id == SEMANTIC_INDEX_ID)
                        & (v.c.base_index_id == eligible.c.index_id)
                        & (v.c.document_id == eligible.c.document_id)
                        & (v.c.version == eligible.c.version)
                        & (v.c.ordinal == eligible.c.ordinal),
                    )
                )
                .order_by(
                    eligible.c.document_id, eligible.c.version, eligible.c.ordinal
                )
                .limit(MAX_CANDIDATES + 1)
            )
            rows = [
                dict(row)
                for row in connection.execute(
                    statement,
                    {
                        "semantic": semantic_query,
                        "lexical": lexical_query,
                    },
                ).mappings()
            ]
            if len(rows) > MAX_CANDIDATES:
                raise RetrievalUnavailable("Authorized corpus exceeds comparison bound")
            for row in rows:
                if (
                    row["semantic_distance"] is None
                    or row["semantic_content_sha256"] != row["content_sha256"]
                    or hashlib.sha256(row["content"].encode()).hexdigest()
                    != row["content_sha256"]
                    or not math.isfinite(float(row["semantic_distance"]))
                ):
                    raise RetrievalUnavailable(
                        "Missing or changed authorized semantic evidence"
                    )
            keyed = {
                f"{r['document_id']}:{r['version']:08}:{r['ordinal']:08}": r
                for r in rows
            }
            keyword = bm25(query, {key: row["content"] for key, row in keyed.items()})
            semantic = sorted(
                keyed, key=lambda key: (keyed[key]["semantic_distance"], key)
            )
            lexical = (
                sorted(keyed, key=lambda key: (keyed[key]["lexical_distance"], key))
                if any(embed(query))
                else []
            )
            fused = reciprocal_rank_fusion([[key for key, _ in keyword], semantic])
            rankings = {
                "lexical": [
                    (key, 1 - float(keyed[key]["lexical_distance"])) for key in lexical
                ],
                "bm25": keyword,
                "semantic": [
                    (key, 1 - float(keyed[key]["semantic_distance"]))
                    for key in semantic
                ],
                "rrf": fused,
            }
            arms = {}
            for mode, ranked in rankings.items():
                arms[mode] = [
                    {
                        **{
                            k: v
                            for k, v in keyed[key].items()
                            if k
                            not in {
                                "semantic_distance",
                                "lexical_distance",
                                "semantic_content_sha256",
                            }
                        },
                        "score": score,
                        "ranking_mode": mode,
                        "observed_at": observed,
                    }
                    for key, score in ranked[:limit]
                ]
            result = {
                "mode": "authorized_local_comparison",
                "arms": arms,
                "candidate_count": len(rows),
                "observed_at": observed,
                "semantic_index_id": SEMANTIC_INDEX_ID,
                "base_index_id": DEFAULT_INDEX_ID,
                "model": MODEL_ID,
                "model_config_sha256": MODEL_CONFIG_SHA256,
                "index_config_sha256": INDEX_CONFIG_SHA256,
                "ranking_config": RANKING_CONFIG,
                "return_count": limit,
                "encoding_ms": round(encoding_ms, 3),
                "generation_status": "not_run",
            }
        return result
