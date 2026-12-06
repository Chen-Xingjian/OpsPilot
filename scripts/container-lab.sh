#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
export PYTHONPATH="$OPSPILOT_ROOT/backend:$OPSPILOT_ROOT"
for tool in kind helm; do
  [[ -x "qa/n20-tools/bin/$tool" ]] || { echo "Project-local container tools are missing; run the documented setup first."; exit 2; }
done
uv run --locked python scripts/setup_container_tools.py --check-only > /dev/null
uv run --locked python scripts/container_rehearsal.py "$@"
