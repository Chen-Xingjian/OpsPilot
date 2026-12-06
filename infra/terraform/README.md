# Singapore demonstration infrastructure

This directory is the N21 main infrastructure source. It uses a distinct S3 backend prepared by [state bootstrap](../state-bootstrap/README.md). Never initialize it with proof-state inputs or use mock test identities as account selections. Current work is local preparation; cloud account plan/apply/connectivity and human review are pending.

Read [the infrastructure plan](../../docs/cloud-infrastructure.md), [identity contract](IDENTITY.md), [cost model](COSTS.md), and [bootstrap templates](bootstrap/README.md) before a future plan. The API/worker containers and existing Helm chart are deliberately local-only. These resources do not make that chart compatible with RDS, real Cognito or cloud ingress.

From the repository root, in Bash:

```bash
source scripts/env.sh
uv run --locked python -m scripts.setup_cloud_tools
bash scripts/cloud-plan-check.sh --output qa/n21-local-first
```

The wrapper copies reviewed source and exact locks into a fresh output folder, initializes with `-backend=false -lockfile=readonly`, validates, and runs mock plan tests. No cloud credentials, actual plan, state mutation or apply is used. Source fixtures are synthetic and explicitly unapproved. The logs/summary remain in the requested fresh folder; repeated runs require a different name.

`versions.tf` intentionally has no bucket/account/role placeholder default. Actual backend configuration comes from reviewed bootstrap output, including the exact key and KMS key ID. Every resource input with operational effect needs an actual approved value; `github_oidc = null` creates no publisher role until real sanitized identity claims have been observed. Runtime secret metadata has no value. RDS creation does not install pgvector or apply application SQL.
