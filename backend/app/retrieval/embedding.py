"""Untrained lexical vectors, not semantic-model embeddings or a provider mock.

Lowercase ASCII words are deterministically hashed to nonnegative count bins.
Cosine distance in PostgreSQL performs ranking. Synonyms and non-English input
are not understood; hash collisions and lexical misses remain real limitations.
"""

import hashlib
import math
import re

from app.retrieval.config import DIMENSIONS


def embed(value: str) -> list[float]:
    vector = [0.0] * DIMENSIONS
    for word in re.findall(r"[a-z0-9]+", value.lower()):
        bucket = int.from_bytes(hashlib.sha256(word.encode()).digest()[:8]) % DIMENSIONS
        vector[bucket] += 1.0
    norm = math.sqrt(sum(item * item for item in vector))
    return [item / norm for item in vector] if norm else vector


def vector_literal(vector: list[float]) -> str:
    if len(vector) != DIMENSIONS or any(not math.isfinite(x) for x in vector):
        raise ValueError("Invalid embedding dimensions or values")
    return "[" + ",".join(format(x, ".9g") for x in vector) + "]"
