#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
opspilot_check_uv_version
[[ "$(node --version)" == "v$(cat .node-version)" ]]
[[ "$(npm --version)" == "11.19.1" ]]
uv sync --locked
npm --prefix frontend ci --ignore-scripts --no-audit --no-fund
