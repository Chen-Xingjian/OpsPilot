#!/usr/bin/env bash
# Local schemas, mock Terraform plans and Helm rendering only. Never apply.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TERRAFORM="${PROOF_TERRAFORM_BIN:-$ROOT/qa/n04-tools/terraform}"
HELM="${PROOF_HELM_BIN:-$ROOT/qa/n04-tools/darwin-arm64/helm}"
PYTHON="${PROOF_PYTHON_BIN:-python3}"
OUT="$ROOT/qa/n04-proof-checks"
mkdir -p "$OUT"
export TF_DATA_DIR="${PROOF_TF_DATA_DIR:-$ROOT/qa/n04-terraform-data}"
export TF_IN_AUTOMATION=1 AWS_EC2_METADATA_DISABLED=true
export AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null
unset AWS_PROFILE AWS_DEFAULT_PROFILE AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_WEB_IDENTITY_TOKEN_FILE AWS_ROLE_ARN
unset AWS_CONTAINER_CREDENTIALS_RELATIVE_URI AWS_CONTAINER_CREDENTIALS_FULL_URI AWS_CONTAINER_AUTHORIZATION_TOKEN AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE
unset TF_CLI_ARGS TF_CLI_ARGS_init TF_CLI_ARGS_validate TF_CLI_ARGS_test

"$TERRAFORM" version -json > "$OUT/terraform-version.json"
"$PYTHON" - "$OUT/terraform-version.json" <<'PY'
import json
import sys
if json.load(open(sys.argv[1]))['terraform_version'] != '1.16.5':
    raise SystemExit('Terraform 1.16.5 is required for the reviewed proof.')
PY
[[ "$("$HELM" version --template '{{.Version}}')" == v4.3.0 ]] || {
  echo 'Helm 4.3.0 is required for the reviewed proof.' >&2
  exit 1
}

"$TERRAFORM" -chdir="$ROOT/infra/proof/terraform" fmt -recursive -check
# Registry access may be needed for the pinned provider; no backend/AWS access.
"$TERRAFORM" -chdir="$ROOT/infra/proof/terraform" init -backend=false -input=false -lockfile=readonly -no-color | tee "$OUT/init.log"
"$TERRAFORM" -chdir="$ROOT/infra/proof/terraform" validate -no-color | tee "$OUT/validate.log"
# The selected file defines mock_provider "aws". These are not account plans.
"$TERRAFORM" -chdir="$ROOT/infra/proof/terraform" test -filter=tests/private_proof.tftest.hcl -no-color | tee "$OUT/terraform-mock-tests.log"
"$PYTHON" "$ROOT/infra/proof/check_helm.py" "$HELM" "$OUT"
echo "Local proof checks passed; no account plan, cloud resources or Kubernetes requests were made."
