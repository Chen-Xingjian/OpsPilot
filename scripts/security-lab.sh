#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
export PYTHONPATH="$OPSPILOT_ROOT/backend:$OPSPILOT_ROOT"
exec uv run --locked python -m scripts.security_regression "$@"
