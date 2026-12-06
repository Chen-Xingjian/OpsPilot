#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
export PYTHONPATH="$OPSPILOT_ROOT/backend:$OPSPILOT_ROOT"
uv run --locked ruff check scripts/release_gate.py scripts/release_build.py tests/tooling/test_release_gate.py tests/tooling/test_release_workflows.py
uv run --locked ruff format --check scripts/release_gate.py scripts/release_build.py tests/tooling/test_release_gate.py tests/tooling/test_release_workflows.py
uv run --locked mypy --explicit-package-bases scripts/release_gate.py scripts/release_build.py tests/tooling/test_release_gate.py tests/tooling/test_release_workflows.py
uv run --locked pytest -q tests/tooling/test_release_gate.py tests/tooling/test_release_workflows.py
