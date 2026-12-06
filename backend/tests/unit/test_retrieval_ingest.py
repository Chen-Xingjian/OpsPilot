"""Content-addressed ingestion rejects changed sources before any database write."""

import hashlib
import shutil
from pathlib import Path

import pytest

from app.db.migrate import ROOT
from app.retrieval.embedding import embed, vector_literal
from app.retrieval.ingest import load_chunks


def test_known_passage_citation_and_exact_source_lines() -> None:
    chunks = load_chunks(ROOT / "data/processed/n05")
    assert len(chunks) == 84
    chosen = next(
        c
        for c in chunks
        if c["document_id"] == "syn-policy-a-01"
        and c["version"] == 2
        and c["citation_location"] == "P01"
    )
    assert "at least 12 hours past promised_at" in chosen["content"]
    assert chosen["source_start_line"] == 9
    assert chosen["source_end_line"] == 11
    assert (
        chosen["content_sha256"]
        == hashlib.sha256(chosen["content"].encode()).hexdigest()
    )


@pytest.mark.parametrize(
    "changed", ["manifest.json", "policies.jsonl", "policies/syn-policy-a-01-v2.md"]
)
def test_changed_source_is_rejected(tmp_path: Path, changed: str) -> None:
    source = ROOT / "data/processed/n05"
    shutil.copytree(source, tmp_path, dirs_exist_ok=True)
    with (tmp_path / changed).open("ab") as handle:
        handle.write(b"\nChanged without a new version.\n")
    with pytest.raises(ValueError, match="manifest|hash"):
        load_chunks(tmp_path)


def test_vector_is_deterministic_bounded_and_explicitly_lexical() -> None:
    assert embed("DELAY delay") == embed("delay")
    assert len(embed("delay")) == 256
    assert sum(x * x for x in embed("delay policy")) == pytest.approx(1)
    assert not any(embed("!?"))
    assert not any(embed("\u4e2d\u6587"))
    with pytest.raises(ValueError):
        vector_literal([1.0])
    with pytest.raises(ValueError):
        vector_literal([float("nan")] * 256)
