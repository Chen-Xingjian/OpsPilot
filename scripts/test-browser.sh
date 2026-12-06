#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
export PLAYWRIGHT_BROWSERS_PATH="$OPSPILOT_ROOT/qa/playwright-browsers"
# Install the locked browser separately: frontend/node_modules/.bin/playwright install chromium --only-shell
npm --prefix frontend run typecheck:e2e
npm --prefix frontend run test:e2e -- "$@"
