#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
exec npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173 --strictPort
