"""Real transactional idempotency and provenance, separate from retrieval ranking."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from sqlalchemy import Engine, func, select

from app.db import models as m
from app.db.migrate import ROOT
from app.retrieval.config import DEFAULT_INDEX_ID
from app.retrieval.ingest import ingest


def run_import(db: Engine) -> dict[str, Any]:
    with db.begin() as connection:
        return ingest(connection, ROOT / "data/processed/n05")


def test_idempotent_and_concurrent_import(db: Engine) -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run_import(db), range(2)))
    assert sorted(result["inserted"] for result in results) == [0, 84]
    with db.connect() as connection:
        assert (
            connection.scalar(select(func.count()).select_from(m.policy_chunks)) == 84
        )
        assert (
            connection.scalar(select(func.count()).select_from(m.retrieval_indexes))
            == 1
        )
    assert run_import(db)["unchanged"] == 84


def test_late_source_failure_rolls_back_whole_index(db: Engine) -> None:
    with db.begin() as connection:
        connection.execute(
            m.policies.update()
            .where(m.policies.c.document_id == "syn-policy-b-12")
            .values(source_sha256="sha256:" + "f" * 64)
        )
    with pytest.raises(ValueError, match="authoritative policy"):
        run_import(db)
    with db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.policy_chunks)) == 0
        assert (
            connection.scalar(select(func.count()).select_from(m.retrieval_indexes))
            == 0
        )


@pytest.mark.parametrize("drift", ["content", "embedding", "config", "extra"])
def test_idempotency_does_not_hide_stored_drift(db: Engine, drift: str) -> None:
    run_import(db)
    with db.begin() as connection:
        chosen = (
            (m.policy_chunks.c.document_id == "syn-policy-a-01")
            & (m.policy_chunks.c.version == 2)
            & (m.policy_chunks.c.ordinal == 1)
        )
        if drift == "content":
            connection.execute(
                m.policy_chunks.update()
                .where(chosen)
                .values(content="Changed without a version")
            )
        elif drift == "embedding":
            connection.execute(
                m.policy_chunks.update()
                .where(chosen)
                .values(embedding="[1," + "0," * 254 + "0]")
            )
        elif drift == "config":
            connection.execute(
                m.retrieval_indexes.update()
                .where(m.retrieval_indexes.c.id == DEFAULT_INDEX_ID)
                .values(embedding_model="other-model")
            )
        else:
            row = dict(
                connection.execute(select(m.policy_chunks).where(chosen))
                .mappings()
                .one()
            )
            row["ordinal"] = 99
            connection.execute(m.policy_chunks.insert(), row)
    with pytest.raises(ValueError, match="drift|Unexpected"):
        run_import(db)
