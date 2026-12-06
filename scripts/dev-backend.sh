#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
# Explicit local-demo opt-in; supplied settings still undergo application validation.
export OPSPILOT_ENV="${OPSPILOT_ENV-development}"
export OPSPILOT_DEV_IDENTITY="${OPSPILOT_DEV_IDENTITY-true}"
exec uv run --locked python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --no-proxy-headers --no-access-log
