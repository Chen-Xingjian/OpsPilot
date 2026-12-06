"""Exact cosine retrieval after live session, policy and version authorization."""

from datetime import datetime
from typing import Any, cast

from sqlalchemy import Connection, func, select, text

from app.auth.store import SessionIdentity
from app.authz.service import AuthorizationService, AuthzError
from app.db import models as m
from app.observability import span
from app.retrieval.config import (
    CHUNKER_VERSION,
    CONFIG_SHA256,
    DEFAULT_INDEX_ID,
    DIMENSIONS,
    MODEL,
    SOURCE_MANIFEST_SHA256,
)
from app.retrieval.embedding import embed, vector_literal


class RetrievalUnavailable(Exception):
    """Missing or incompatible maintenance index; never expose database details."""


class RetrievalService:
    def __init__(
        self, authorization: AuthorizationService, index_id: str = DEFAULT_INDEX_ID
    ) -> None:
        self.authorization = authorization
        self.index_id = index_id

    def _search(
        self,
        connection: Connection,
        identity: SessionIdentity,
        query: str,
        region: str,
        limit: int,
        as_of: datetime | None,
    ) -> list[dict[str, Any]]:
        with span(
            "retrieval", "retrieval.search", attributes={"retrieval_version": MODEL}
        ) as event:
            result = self._search_authorized(
                connection, identity, query, region, limit, as_of
            )
            event.attribute("result_count", len(result))
            return result

    def _search_authorized(
        self,
        connection: Connection,
        identity: SessionIdentity,
        query: str,
        region: str,
        limit: int,
        as_of: datetime | None,
    ) -> list[dict[str, Any]]:
        if (
            not query.strip()
            or len(query) > 2000
            or isinstance(limit, bool)
            or not 1 <= limit <= 10
        ):
            raise AuthzError(422, "INVALID_REQUEST")
        observed_at = (
            as_of
            if as_of is not None
            else cast(datetime, connection.scalar(select(func.clock_timestamp())))
        )
        scope = self.authorization._policy_scope(identity, region, observed_at)
        index = (
            connection.execute(
                select(m.retrieval_indexes)
                .where(
                    m.retrieval_indexes.c.id == self.index_id,
                    m.retrieval_indexes.c.config_sha256 == CONFIG_SHA256,
                    m.retrieval_indexes.c.embedding_model == MODEL,
                    m.retrieval_indexes.c.dimensions == DIMENSIONS,
                    m.retrieval_indexes.c.chunker_version == CHUNKER_VERSION,
                    m.retrieval_indexes.c.source_manifest_sha256
                    == SOURCE_MANIFEST_SHA256,
                )
                .with_for_update(read=True)
            )
            .mappings()
            .one_or_none()
        )
        if index is None:
            raise RetrievalUnavailable()
        vector = embed(query)
        if not any(vector):
            return []
        c, p = m.policy_chunks, m.policies
        # Lock authoritative metadata and chunks until after the parent service's
        # final session-expiry check. Materialization prevents an approximate
        # global top-k from starving an authorized subset. The HNSW index is not
        # an authorization boundary or a claimed performance improvement.
        eligible = (
            select(
                c.c.index_id,
                c.c.document_id,
                c.c.version,
                c.c.ordinal,
                c.c.content,
                c.c.content_sha256,
                c.c.citation_location,
                c.c.source_start_line,
                c.c.source_end_line,
                c.c.embedding,
                p.c.title,
                p.c.source_path,
                p.c.source_sha256,
                p.c.valid_from,
                p.c.valid_to,
                p.c.region,
            )
            .select_from(
                c.join(
                    p,
                    (c.c.document_id == p.c.document_id) & (c.c.version == p.c.version),
                )
            )
            .where(
                *scope,
                c.c.index_id == self.index_id,
                c.c.source_sha256 == p.c.source_sha256,
            )
            .with_for_update(read=True, of=[p, c])
            .cte("eligible")
            .prefix_with("MATERIALIZED")
        )
        distance = eligible.c.embedding.op("<=>")(
            text("CAST(:query_vector AS vector)")
        ).label("distance")
        statement = (
            select(
                *[column for column in eligible.c if column.name != "embedding"],
                distance,
            )
            .order_by(
                distance, eligible.c.document_id, eligible.c.version, eligible.c.ordinal
            )
            .limit(limit)
        )
        rows = connection.execute(
            statement, {"query_vector": vector_literal(vector)}
        ).mappings()
        return [
            {
                **dict(row),
                "distance": float(row["distance"]),
                "embedding_model": MODEL,
                "observed_at": observed_at,
            }
            for row in rows
        ]

    def search(
        self,
        token: str,
        query: str,
        region: str,
        *,
        limit: int = 5,
        as_of: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """as_of is a trusted offline rehearsal input, never an HTTP parameter."""
        with self.authorization._transaction(token) as (connection, identity):
            result = self._search(connection, identity, query, region, limit, as_of)
        return result

    def tool_search(
        self, token: str, run_id: str, order_id: str, query: str, *, limit: int = 5
    ) -> list[dict[str, Any]]:
        with self.authorization._transaction(token) as (connection, identity):
            run = self.authorization._run(
                connection, identity, run_id, originating_session=True
            )
            if run["workflow"] != "order_support":
                raise AuthzError(403, "FORBIDDEN")
            order = self.authorization._order(connection, identity, order_id)
            result = self._search(
                connection, identity, query, order["region"], limit, None
            )
        return result

    def order_evidence(
        self, token: str, order_id: str, query: str, *, limit: int = 5
    ) -> dict[str, Any]:
        """Read one owned order and applicable passages under one live authority."""
        with self.authorization._transaction(token) as (connection, identity):
            order = self.authorization._order(connection, identity, order_id)
            passages = self._search(
                connection, identity, query, order["region"], limit, None
            )
            result = {
                "order": order,
                "passages": passages,
                "identity": {
                    "user_id": identity.user_id,
                    "org_id": identity.org_id,
                    "role": identity.role,
                },
                "mode": "local_lexical_vector_baseline",
                "generation_status": "not_run",
            }
        return result
