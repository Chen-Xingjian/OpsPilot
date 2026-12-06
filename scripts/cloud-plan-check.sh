#!/usr/bin/env bash
# Validation only. No credentials, backend initialization, account plan or apply.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
umask 077
uv run --locked python -m scripts.cloud_preflight "$@"
