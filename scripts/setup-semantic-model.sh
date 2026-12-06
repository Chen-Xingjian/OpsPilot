#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
# Explicit maintenance: download only the fixed manifest assets, then run locally.
PYTHONPATH=backend uv run --locked python -m app.retrieval.semantic --download
