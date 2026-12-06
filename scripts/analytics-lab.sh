#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
export PYTHONPATH="$OPSPILOT_ROOT/backend:$OPSPILOT_ROOT"
if [[ "${1:-}" == "--skip-build" ]]; then
  shift
else
  npm --prefix frontend run build
fi
exec uv run --locked python -m app.auth.workbench_lab --analytics --actor analyst --port 9743 "$@"
