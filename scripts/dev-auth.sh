#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
export PYTHONPATH="$OPSPILOT_ROOT/backend:$OPSPILOT_ROOT"
if [[ "${OPSPILOT_AUTH_ENABLED:-false}" != "true" ]]; then
  echo "Enable real authentication configuration before starting this server." >&2
  exit 1
fi
if [[ "${OPSPILOT_DEV_IDENTITY:-false}" != "false" ]]; then
  echo "Disable the development identity for the authentication server." >&2
  exit 1
fi
if [[ "${OPSPILOT_AUTH_ORIGIN:-}" != "https://localhost:8443" ]]; then
  echo "This local server requires the exact origin https://localhost:8443." >&2
  exit 1
fi
if [[ ! -f "${OPSPILOT_TLS_CERT:-}" || ! -r "${OPSPILOT_TLS_CERT:-}" ||
      ! -f "${OPSPILOT_TLS_KEY:-}" || ! -r "${OPSPILOT_TLS_KEY:-}" ]]; then
  echo "Set readable OPSPILOT_TLS_CERT and OPSPILOT_TLS_KEY files." >&2
  exit 1
fi
if [[ ! -f "$OPSPILOT_ROOT/frontend/dist/index.html" ||
      ! -d "$OPSPILOT_ROOT/frontend/dist/assets" ]]; then
  echo "Build the frontend first: npm --prefix frontend run build" >&2
  exit 1
fi
exec uv run --locked uvicorn app.auth.server:app \
  --host 127.0.0.1 --port 8443 \
  --ssl-certfile "$OPSPILOT_TLS_CERT" --ssl-keyfile "$OPSPILOT_TLS_KEY" \
  --no-proxy-headers --no-access-log
