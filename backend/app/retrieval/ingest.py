"""Atomic, idempotent import of the frozen public synthetic policy paragraphs.

This is an internal maintenance operation, never an HTTP or model tool. Policy
authority stays in policy_versions; ingestion cannot grant a role or publish a
document. A changed source/configuration requires an explicit new version.
"""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from data.validate import descendant
from sqlalchemy import Connection, select, text
from sqlalchemy.dialects.postgresql import insert

from app.db import models as m
from app.retrieval.config import (
    CHUNKER_VERSION,
    CONFIG_SHA256,
    DEFAULT_INDEX_ID,
    DIMENSIONS,
    MODEL,
    SOURCE_MANIFEST_SHA256,
)
from app.retrieval.embedding import embed, vector_literal


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def load_chunks(directory: Path) -> list[dict[str, Any]]:
    """Capture bytes once and validate them before deriving line citations."""
    manifest_bytes = (directory / "manifest.json").read_bytes()
    if _digest(manifest_bytes) != SOURCE_MANIFEST_SHA256:
        raise ValueError("Unrecognized source manifest; version the ingestion config")
    manifest = json.loads(manifest_bytes)

    def capture(path: str) -> bytes:
        if path not in manifest["hashes"]:
            raise ValueError("Source is not listed in the frozen manifest")
        content = descendant(directory, path).read_bytes()
        if "sha256:" + _digest(content) != manifest["hashes"][path]:
            raise ValueError("Source hash mismatch")
        return content

    documents = [json.loads(row) for row in capture("policies.jsonl").splitlines()]
    chunks: list[dict[str, Any]] = []
    for document in documents:
        source = capture(document["source_path"])
        if "sha256:" + _digest(source) != document["source_sha256"]:
            raise ValueError("Policy and manifest hashes disagree")
        lines = source.decode("utf-8").splitlines()
        sections = [
            (i, match.group(1))
            for i, line in enumerate(lines)
            if (match := re.fullmatch(r"## (P[0-9]{2})", line))
        ]
        if not sections or len({name for _, name in sections}) != len(sections):
            raise ValueError("Missing or duplicate paragraph citation")
        for ordinal, (start, name) in enumerate(sections, start=1):
            end = sections[ordinal][0] if ordinal < len(sections) else len(lines)
            while end > start and not lines[end - 1].strip():
                end -= 1
            content = "\n".join(lines[start:end])
            if not 1 <= len(content) <= 8000:
                raise ValueError("Paragraph size exceeds the fixed baseline contract")
            chunks.append(
                {
                    "index_id": DEFAULT_INDEX_ID,
                    "document_id": document["document_id"],
                    "version": document["version"],
                    "ordinal": ordinal,
                    "content": content,
                    "content_sha256": _digest(content.encode()),
                    "source_sha256": document["source_sha256"],
                    "citation_location": name,
                    "source_start_line": start + 1,
                    "source_end_line": end,
                    "embedding": vector_literal(embed(content)),
                }
            )
    return chunks


def ingest(connection: Connection, directory: Path) -> dict[str, Any]:
    """Caller must own a transaction; failure rolls back the complete ingestion."""
    if not connection.in_transaction():
        raise ValueError("Ingestion requires a caller-owned transaction")
    chunks = load_chunks(directory)
    connection.execute(text("SET LOCAL statement_timeout = '5s'"))
    connection.execute(text("SET LOCAL lock_timeout = '2s'"))
    # Serialize repeated imports of this configuration without publishing a
    # partially populated index or racing a competing maintenance operation.
    connection.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": int(CONFIG_SHA256[:15], 16)},
    )
    index = {
        "id": DEFAULT_INDEX_ID,
        "config_sha256": CONFIG_SHA256,
        "embedding_model": MODEL,
        "dimensions": DIMENSIONS,
        "chunker_version": CHUNKER_VERSION,
        "source_manifest_sha256": SOURCE_MANIFEST_SHA256,
    }
    connection.execute(
        insert(m.retrieval_indexes)
        .values(**index, created_at=datetime.now(UTC))
        .on_conflict_do_nothing(index_elements=["id"])
    )
    stored_index = (
        connection.execute(
            select(m.retrieval_indexes)
            .where(m.retrieval_indexes.c.id == DEFAULT_INDEX_ID)
            .with_for_update()
        )
        .mappings()
        .one()
    )
    if any(stored_index[key] != value for key, value in index.items()):
        raise ValueError("Index identity collision or configuration drift")
    existing = {
        (row["document_id"], row["version"], row["ordinal"]): row
        for row in connection.execute(
            select(m.policy_chunks)
            .where(m.policy_chunks.c.index_id == DEFAULT_INDEX_ID)
            .with_for_update()
        ).mappings()
    }
    keys = {(c["document_id"], c["version"], c["ordinal"]) for c in chunks}
    if not set(existing) <= keys:
        raise ValueError("Unexpected stored chunks; explicit reindex repair required")
    inserted = 0
    for chunk in chunks:
        source_hash = connection.execute(
            select(m.policies.c.source_sha256)
            .where(
                m.policies.c.document_id == chunk["document_id"],
                m.policies.c.version == chunk["version"],
            )
            .with_for_update(read=True)
        ).scalar_one_or_none()
        if source_hash != chunk["source_sha256"]:
            raise ValueError("Missing or changed authoritative policy source")
        prior = existing.get((chunk["document_id"], chunk["version"], chunk["ordinal"]))
        if prior is not None:
            if any(
                prior[key] != value
                for key, value in chunk.items()
                if key != "embedding"
            ):
                raise ValueError("Stored chunk drift; explicit reindex repair required")
            # pgvector stores float32. Compare the actual database vector rather
            # than a serialized Python float string.
            distance = connection.scalar(
                text(
                    "SELECT embedding <-> CAST(:embedding AS vector) "
                    "FROM policy_chunks "
                    "WHERE index_id=:index_id AND document_id=:document_id "
                    "AND version=:version AND ordinal=:ordinal"
                ),
                chunk,
            )
            if distance != 0:
                raise ValueError(
                    "Stored embedding drift; explicit reindex repair required"
                )
        else:
            connection.execute(m.policy_chunks.insert(), chunk)
            inserted += 1
    return {
        "index_id": DEFAULT_INDEX_ID,
        "inserted": inserted,
        "unchanged": len(chunks) - inserted,
    }
