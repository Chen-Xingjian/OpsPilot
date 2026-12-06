"""Frozen baseline configuration; a change produces a different index identity."""

import hashlib
import json

DIMENSIONS = 256
MODEL = "sha256-word-count-v1"
CHUNKER_VERSION = "n05-paragraph-lines-v1"
SOURCE_MANIFEST_SHA256 = (
    "6c08045ddf707b64504a7f1bd1da817f0a45f0132fbb56bf4dcf17f3615856db"
)
CONFIG = {
    "embedding_model": MODEL,
    "dimensions": DIMENSIONS,
    "chunker_version": CHUNKER_VERSION,
    "ranking": "exact-authorized-cosine-v1",
    "source_manifest_sha256": SOURCE_MANIFEST_SHA256,
}
CONFIG_SHA256 = hashlib.sha256(
    json.dumps(CONFIG, sort_keys=True, separators=(",", ":")).encode()
).hexdigest()
DEFAULT_INDEX_ID = "n10-" + CONFIG_SHA256[:48]
