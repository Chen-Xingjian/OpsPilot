"""Deterministic keyword ranking and fusion over an already authorized corpus.

Callers must filter organization, role, publication and policy time before
supplying documents or rankings. Corpus statistics are scoped to that supplied
set; this module does not perform authorization or retrieve additional content.
The ASCII tokenizer is an explicit English baseline, not multilingual analysis.
"""

import math
import re
from collections import Counter


def tokenize(text: str) -> list[str]:
    """Lowercase ASCII words/digits, without stemming or synonym expansion."""
    return re.findall(r"[a-z0-9]+", text.lower())


def bm25(
    query: str,
    documents: dict[str, str],
    *,
    k1: float = 1.2,
    b: float = 0.75,
) -> list[tuple[str, float]]:
    """Rank positive keyword matches using BM25 and stable identifier ties.

    Query terms contribute once each. Empty documents count toward corpus size
    and average length, but cannot match. Unmatched queries return no hits.
    """
    if isinstance(k1, bool) or not math.isfinite(k1) or k1 <= 0:
        raise ValueError("BM25 k1 must be finite and positive")
    if isinstance(b, bool) or not math.isfinite(b) or not 0 <= b <= 1:
        raise ValueError("BM25 b must be finite and between zero and one")
    terms = set(tokenize(query))
    if not terms or not documents:
        return []
    counts = {key: Counter(tokenize(value)) for key, value in documents.items()}
    lengths = {key: sum(value.values()) for key, value in counts.items()}
    average_length = sum(lengths.values()) / len(documents)
    if average_length == 0:
        return []
    frequency = {
        term: sum(term in document for document in counts.values()) for term in terms
    }
    idf = {
        term: math.log1p(
            (len(documents) - frequency[term] + 0.5) / (frequency[term] + 0.5)
        )
        for term in terms
    }
    scores: list[tuple[str, float]] = []
    for key, document in counts.items():
        normalization = 1 - b + b * lengths[key] / average_length
        contributions: list[float] = []
        # Sorted terms keep the same floating-point accumulation across runs.
        for term in sorted(terms):
            tf = document[term]
            if tf:
                # Dividing through by k1 avoids overflow for large finite k1.
                if k1 > 1:
                    weight = tf * (1 + 1 / k1) / (tf / k1 + normalization)
                else:
                    weight = tf * (k1 + 1) / (tf + k1 * normalization)
                contributions.append(idf[term] * weight)
        score = math.fsum(contributions)
        if not math.isfinite(score):
            raise ValueError("BM25 produced a non-finite score")
        if score > 0:
            scores.append((key, score))
    return sorted(scores, key=lambda item: (-item[1], item[0]))


def reciprocal_rank_fusion(
    rankings: list[list[str]], *, rank_constant: int = 60
) -> list[tuple[str, float]]:
    """Combine one contribution per identifier per input ranking.

    Duplicate identifiers are removed before assigning one-based ranks. Empty
    inputs contribute nothing. Rankings must describe the same authorized
    candidate corpus; the caller owns this eligibility and comparability check.
    """
    if (
        isinstance(rank_constant, bool)
        or not isinstance(rank_constant, int)
        or rank_constant <= 0
    ):
        raise ValueError("RRF rank_constant must be a positive integer")
    contributions: dict[str, list[float]] = {}
    for ranking in rankings:
        for rank, key in enumerate(dict.fromkeys(ranking), start=1):
            contributions.setdefault(key, []).append(1 / (rank_constant + rank))
    return sorted(
        ((key, math.fsum(values)) for key, values in contributions.items()),
        key=lambda item: (-item[1], item[0]),
    )
