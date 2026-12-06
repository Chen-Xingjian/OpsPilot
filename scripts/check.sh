#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
opspilot_check_uv_version
[[ "$(node --version)" == "v$(cat .node-version)" ]]
[[ "$(npm --version)" == "11.19.1" ]]
uv run --locked python -c 'import pathlib,platform; assert platform.python_version() == pathlib.Path(".python-version").read_text().strip()'
uv run --locked ruff check backend data evals scripts/check_secrets.py scripts/release_gate.py scripts/rc_manifest.py scripts/release_build.py scripts/cloud_candidate.py scripts/sprint1_regression.py scripts/security_regression.py scripts/container_gateway.py scripts/container_rehearsal.py scripts/rollback_rehearsal.py scripts/setup_container_tools.py scripts/setup_cloud_tools.py scripts/cloud_preflight.py tests/tooling tests/data tests/smoke tests/performance
uv run --locked ruff format --check backend data evals scripts/check_secrets.py scripts/release_gate.py scripts/rc_manifest.py scripts/release_build.py scripts/cloud_candidate.py scripts/sprint1_regression.py scripts/security_regression.py scripts/container_gateway.py scripts/container_rehearsal.py scripts/rollback_rehearsal.py scripts/setup_container_tools.py scripts/setup_cloud_tools.py scripts/cloud_preflight.py tests/tooling tests/data tests/smoke tests/performance
uv run --locked mypy
uv run --locked mypy --explicit-package-bases scripts/check_secrets.py scripts/release_gate.py scripts/rc_manifest.py scripts/release_build.py scripts/cloud_candidate.py tests/tooling/test_release_gate.py tests/tooling/test_rc_manifest.py tests/tooling/test_rc_secret_metadata.py tests/tooling/test_uv_version_guard.py tests/tooling/test_release_workflows.py tests/tooling/test_n22_cloud_manifests.py scripts/sprint1_regression.py scripts/security_regression.py scripts/container_gateway.py scripts/container_rehearsal.py scripts/rollback_rehearsal.py tests/tooling/test_sprint1_regression.py tests/tooling/test_security_regression.py tests/tooling/test_container_gateway.py tests/tooling/test_container_rehearsal.py tests/tooling/test_n27_rollback.py tests/tooling/test_n28_restore.py scripts/setup_container_tools.py scripts/setup_cloud_tools.py scripts/cloud_preflight.py tests/tooling/test_n20_tool_setup.py tests/tooling/test_n20_manifests.py tests/tooling/test_cloud_preflight.py
uv run --locked mypy --explicit-package-bases tests/performance
uv run --locked pytest backend/tests --ignore=backend/tests/database tests/tooling tests/data tests/performance
bash scripts/check-db.sh
uv run --locked python -m data.generate --output data/processed/n05 --check
uv run --locked python -m data.validate data/processed/n05
npm --prefix frontend run lint
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build
uv run --locked python scripts/check_secrets.py
uv run --locked pip-audit --progress-spinner off
npm --prefix frontend audit
