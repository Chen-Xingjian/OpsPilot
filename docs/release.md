# Release preparation and promotion boundaries

N22 is delivery node 22: continuous integration (CI) and Git-recorded deployment changes (GitOps). The current implementation prepares and checks local release candidates. It does **not** implement a trusted end-to-end ECR publication or protected GitOps promotion. ECR is the AWS image registry. Actual repository protections, eligible human review, identity claims, account, budget, retention and target authorization remain unverified or unspecified.

## Implemented local chain

1. `scripts/release_build.py` captures all tracked and untracked publication-eligible files using Git's ignore rules, hashes their contents, and records whether they match a clean commit. It builds separate API, web and frontend-builder images for `linux/amd64`. The previous ARM local rehearsal remains a different artifact.
2. Only files in that frozen snapshot are copied into a fresh owned staging context; Git-ignored files cannot enter through a broader Docker ignore rule. Symlinks or changed bytes are rejected, and the context is rechecked before/after builds. Every image uses its Dockerfile from that same captured context. Actual Docker inspection establishes image identity and architecture. Trivy produces raw vulnerability/secret results and an SPDX software inventory. A local execution receipt binds the source and image to those files; it is self-authored evidence, not a signed remote build attestation.
3. `scripts/release_gate.py` validates the source, artifact hashes, platform, subjects, timestamps and scan outcomes. HIGH/CRITICAL findings and secrets block the local candidate. Missing, stale, inconsistent or failed evidence is invalid. Scanner execution success is distinct from an acceptable scan result. No ignore or automatic exception option is exposed by this gate.
4. Local validation can establish evidence consistency. It never supplies human acceptance, trusted remote provenance, repository protection or publication authorization.

The `source.base_commit` field identifies the checkout's Git base. When files are changed or untracked, `source.status` is `working_tree` and `source.commit` is null. A content hash does not turn these bytes into a committed or reviewed release. The build detects source changes during execution and retains the failed attempt rather than silently refreshing its manifest.

Docker's image ID identifies image configuration. A registry manifest digest identifies the exact registry artifact. These are different objects even though both use `sha256:` syntax. The current collector leaves `manifest_digest` null because it does not push to or inspect ECR. Do not copy an image ID into a deployment digest field.


The local gate verifies the pinned scanner binary checksum, the raw scan subject, the SPDX container subject/relationship and the vulnerability database metadata. Scan/database times must be qualified and within24hours; the database must not be past its next-update deadline. Rehashed artifacts from another image, outdated databases and an unbound working-tree commit are rejected. These integrity checks do not establish independent remote trust.

## Local commands and observable results

Use a normal terminal in the active local project. Docker with its Buildx plugin must be available and running; only a verified local Unix-socket engine is allowed. The collector explicitly uses Buildx with the local default builder, `--load` and `linux/amd64`; it does not permit legacy-builder fallback. An isolated Docker configuration inherits no registry credentials or builder overrides. On macOS it exposes only Docker Desktop's installed plugin directory so isolating credentials does not hide Buildx. Tool/provider and vulnerability-database downloads are public downloads, not cloud-account operations.

```bash
bash
cd "$(git rev-parse --show-toplevel)"
source scripts/env.sh
export PYTHONPATH="$OPSPILOT_ROOT/backend:$OPSPILOT_ROOT"
uv run --locked python -m scripts.setup_container_tools
bash scripts/check-release.sh
uv run --locked python -m scripts.release_build --output qa/n22-release-owner-first
```

The contract check runs lint, types and negative policy/workflow cases. The build then prints the image name and target platform as each stage begins. A build or scan can take several minutes; command records and original logs remain under the selected output directory. Always choose a new immediate `qa/n22-release-*` directory; existing results are not overwritten.

When collection completes, inspect `bundle.json` and `summary.json`. Exit code 0 means local evidence is consistent with the local policy; it is not release approval. Exit code 3 means the collected evidence identifies release blockers, such as HIGH/CRITICAL findings. Exit code 2 means a command or evidence validation failed. An interrupted run is not a successful candidate. Read structured command/cleanup fields; legacy prose in a reused command helper cannot override them.

Recheck a completed bundle against the current source:

```bash
uv run --locked python -m scripts.release_gate qa/n22-release-owner-first/bundle.json
uv run --locked python -m scripts.release_gate qa/n22-release-owner-first/bundle.json --mode promotion
```

Promotion mode deliberately remains blocked: the trusted remote-build/registry verifier, fresh GitHub review/environment verifier and authorized-target/cloud business proof are not connected. Adding `human_approved: true`, replacing a hash or supplying a manifest-looking string cannot open that path. Do not present this refusal as a demonstrated real GitHub environment protection.

If Docker is unavailable, start Docker Desktop and run again in a fresh directory. If a public download fails, retain the failure and retry after restoring normal network access; do not disable TLS checking. If source changed during collection, finish editing and rebuild a new candidate. If a vulnerability remains, follow the [dependency update runbook](runbooks/dependency-update.md); a repeated run does not erase the original failure. Local images, caches and logs remain after collection. No cloud resources or application containers are created by the build collector. Remove only specifically identified local artifacts when they are no longer needed; this procedure does not perform a global Docker prune.

## Prepared GitHub workflows

`.github/workflows/ci.yml` runs on pull requests, branch pushes and explicit dispatch. Its application, release-contract, infrastructure and actual-image jobs have read-only repository permissions and no AWS identity. The image job builds the actual amd64 images and scans them; it does not substitute synthetic passing reports. `required-checks` runs even when dependencies fail and rejects failed, cancelled, skipped or missing job results. Remote check names and application IDs must still be observed before configuring required branch checks.

`.github/workflows/release.yml` is **manual candidate preparation only**. It requires an explicit default-branch dispatch and a configured preparation switch, uses the named `opspilot-release-candidate` environment, then rebuilds and checks the checked-out source. This switch authorizes only that preparation path; it is not a human review result. The workflow has no `id-token: write`, stored cloud key, image-push command or GitOps mutation. Merely naming an environment does not prove that required reviewers or protection rules are enforced on the actual account.

Current image vulnerabilities can correctly fail CI. Keep that failure visible. Actual hosted-runner execution, intentional remote failing-PR observations, protected merges and eligible current-revision approvals have not been supplied by local workflow tests.

## Reviewable design for the missing external chain

The following is a staged integration plan, not an installed publisher. Do not enable an automatic push event or add cloud privileges to pull-request jobs to complete it.

| Stage | Required implementation and evidence before use |
|---|---|
| Reviewed source | Bind a clean source commit **C** to actual required checks and a genuine eligible non-author review of the affected revision. Verify current repository rules and supported environment protections through trusted platform observations, not a user-uploaded approval JSON. Resolve any merge-commit versus reviewed-head relationship explicitly. |
| Trusted build and scan | Build C in an isolated unprivileged trusted workflow; preserve platform-specific inventory, provenance and raw scans. Use an actual OCI-aware artifact path that retains attestations. Verify all images, including the builder's supply-chain risk, and bind scans to exact artifact subjects. The local self-authored receipt cannot substitute for this trust boundary. |
| Protected publication | Add a separately reviewed manual publisher job only after its exact target and effective environment controls are known. Revalidate trusted-run/source/artifact identity immediately before use; never consume arbitrary fork-PR artifacts or mutable tags. The selected artifact-copy mechanism must preserve the tested bytes and metadata without an unreviewed rebuild. This copier/verifier is not currently implemented. |
| Short-lived identity | Grant `id-token: write` only to that publisher job. Check actual sanitized OpenID Connect (OIDC) claims, including immutable repository/owner IDs, audience, subject, branch and environment, against the prepared AWS trust. Do not assume an old name-only subject. Use the narrow ECR-only role from the infrastructure plan; it grants no Terraform, EKS deployment, state or secret access. Actual allowed and denied role assumption is still required. |
| ECR publication | Publish only the reviewed API and web artifacts to the exact two authorized repositories. Obtain the registry manifest digests and verify the resulting artifacts and evidence. Retain source-C-to-digest linkage. A successful upload alone does not authorize deployment. |
| GitOps promotion | Prepare a separately reviewed deployment commit **D** containing chart and nonsecret environment values. The Application's `targetRevision` is D; `release.sourceCommit` is C. Keeping them separate avoids a self-referential commit hash. Set `images.backend.repository/digest`, `images.web.repository/digest` and `release.platform=linux/amd64` in `infra/gitops/environments/demo.yaml`. Never put credentials or local image IDs there. |
| Reconciliation and verification | After exact authorization, observe managed Argo CD synchronization and failures for D, then verify cloud login, denied access, both workflows, cancellation/recovery and release identity on the same digests. The prepared control chart uses no automatic synchronization or pruning. Cloud manifests and templates do not prove a live deployment. |

The existing `infra/gitops/control` chart binds an exact deployment commit and an exact image-source commit separately. Its syntax checks cannot prove that a digest came from a trusted registry. The environment values remain intentionally incomplete until a reviewed target exists.

Rollback also needs a known previously approved digest/configuration and proof that the current database schema supports it. Updating desired Git state is different from restoring data. No previously working cloud release or restore evidence exists yet, so a currently executable cloud rollback cannot be claimed. Keep migration/admin privileges separate from application runtime privileges and prepare the compatibility/restore plan before a shared migration.

## Primary references

- [GitHub secure workflow guidance](https://docs.github.com/en/actions/reference/security/secure-use): read-only defaults, narrowly scoped privileges and untrusted-code boundaries.
- [GitHub OIDC claims](https://docs.github.com/en/actions/reference/security/oidc): actual subject and immutable identity claims must be verified.
- [Docker build attestations](https://docs.docker.com/build/metadata/attestations/): provenance/SBOM attachment and image-store support matter; classic local loading can lose attestations.
- [GitHub environment protection](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments): account capabilities and real settings must be checked before claiming enforcement.
- [Trivy v0.76.1 checksums](https://github.com/aquasecurity/trivy/releases/download/v0.76.1/trivy_0.76.1_checksums.txt): pinned tool download integrity, separate from scan database freshness.

These references inform the design. They do not certify the current repository or account configuration. No remote publication, deployment, paid call or human acceptance is implied by this document.


## Read-only repository observation, 2026-10-29

The existing target is private and its observed default branch is `codex/n03-skeleton`, not `main`. The authenticated read-only preflight returned HTTP403 for branch protection/rulesets with the platform's plan-upgrade requirement, and zero deployment environments. No settings or branches were changed. Administrative access does not make unsupported protection features enforceable. Configure a suitable verified governance route before protected publication; do not make the repository public, purchase a plan, rename branches or substitute self-approval automatically. These observations are time-specific and must be refreshed before actual use.


## N24 candidate review boundary

The [candidate protocol](cloud-candidate.md) supplies ten business scenarios and `scripts/check-cloud-candidate.sh` for offline evidence consistency. Its output deliberately separates `evidence_consistency` and caller-reported outcomes from actual cloud verification. It has no network client, no credential handling and no promotion capability; the formal gate remains blocked because the remote trust and real-execution chain is unavailable. It does not replace `release_gate.py` or its existing blockers. Source/manifest identity, genuine review, real identity/model/business operation, worker recovery and observability must be verified against the exact authorized target. The November1 forecast is not evidence of completion.


## Proposed final-acceptance snapshot

N30 (delivery node 30) prepares a release-candidate (RC) proposal. G4 is the
project's fourth release gate, which requires actual candidate checks and a human
freeze decision. The local manifest utility cannot pass G4, approve a release or
execute sealed evaluation. It never invokes Docker, cloud services or a model.

On a maintainer checkout with an existing proposal, after local setup:

```bash
cd "$(git rev-parse --show-toplevel)"
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m scripts.rc_manifest verify
```

A valid existing proposal prints `status: proposal_verified`, `g4: blocked`,
`source_sha256` and `manifest_sha256`, with exit code 0. This is a content-integrity
result only. Invalid or stale proposals print `status: invalid_proposal`,
`g4: blocked`, with exit code 1 and no source contents. No database or browser is
required. Verification writes no manifest and performs no cleanup.

The maintainer creates a proposal only when the exact source and public
`release/acceptance-criteria.json` are ready:

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m scripts.rc_manifest prepare
```

Preparation creates only the fresh `release/rc-manifest.json` and refuses to
overwrite an existing file or traverse a symlink. Preserve a previous proposal in
private evidence before a separately reviewed revision; do not delete a failing
proposal merely to regenerate a passing checksum. There is no `freeze` command.

The proposal records a public source path-to-SHA256 map, dependency/toolchain
pins, synthetic data, model/prompt/generation inputs, retrieval parameters,
scorer/public protocol, tool permissions/workflow, deployment configuration and
acceptance criteria. It reads no private reports or sealed data. Public documents
and evaluation files have an explicit allowlist in addition to Git ignore rules;
new legitimate files require a reviewed allowlist change. Model manifest pins are
bound, but installed model weights are not inspected or downloaded. Parameters
are bound by their complete defining source files without importing app code.

Only the exact output manifest path is excluded from its source map, avoiding a
self-referential hash. Its own `manifest_sha256` binds the canonical JSON body
without that field; the private handoff separately records the actual file hash.
The snapshot binds names and bytes, not execute permissions, a filesystem-wide
atomic snapshot, signed provenance or review authenticity. A concurrent writer is
outside this read-only consistency check's trust boundary; capture/recheck the
source at execution and handoff. Git base and reported cleanliness are contextual
metadata: assume-unchanged/skip-worktree flags can hide modifications from Git
status, so `source_commit` and every approved-release field remain null even if
Git reports clean. `source.status` is always `working_tree_proposal`.

Verification recomputes the complete expected proposal. Missing, changed or extra
public source; ignored tracked files; unsafe paths; symlinks; duplicate JSON keys;
unknown approval fields; or a forged passed gate invalidate it. Rehashing a claim
such as `status: frozen` does not grant authority. Neither a zero exit code nor a
content hash replaces required checks, eligible human review, an owner decision,
a registry digest or actual cloud evidence. Final acceptance still needs the
separate evaluator handoff and the unchanged project gates.

The setup and full-check wrappers accept the exact pinned uv numeric version with
or without its upstream hash/date/platform build suffix. A different version,
arbitrary suffix or extra output still fails; this output-format compatibility
change does not upgrade uv or relax the dependency locks.


The secret scanner recognizes individual RC digest properties only after the
strict proposal verifier succeeds and the manifest retains its generated
canonical JSON format. It recomputes the body hash and validates every allowed
property/value occurrence. This classification applies only to the hex-entropy
detector; other detector types and actual source secrets remain findings. A
changed source, forged approval, unknown digest reuse, escaped/ambiguous value or
unavailable verifier receives no RC metadata exception. No file or detector is
skipped, and the classification provides no approval or provenance guarantee.
