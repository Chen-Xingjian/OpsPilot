# Reviewed GitOps preparation

- `control/` renders the exact managed Argo CD AppProject/Application. Its defaults intentionally fail validation.
- `environments/demo.yaml` is an unconfigured workload values file. Supply reviewed non-secret values there in a future authorized promotion; it currently causes cloud-chart rendering to fail.
- `bootstrap/enable-network-policy.yaml` is a separate platform prerequisite, outside workload Argo permissions. It has not been applied.

Image source commit and deployment configuration commit are separate immutable identifiers. Keep both, the target-platform registry digests, actual scan/inventory/provenance and permitted target in the release record. Do not use a local Docker configuration ID as an ECR manifest digest.

Read [the cloud deployment contract](../../docs/cloud-deployment.md) and [release controls](../../docs/release.md). No image publishing, repository write, automatic sync, pruning or cloud bootstrap is authorized by these files.
