# Release rollback and migration compatibility

This runbook separates a newly owned local rehearsal from an authorized cloud rollback. A locally verified baseline is not a genuinely reviewed production release. Local Git and Helm reconciliation do not establish managed Argo CD, registry publication, cloud identity or cloud recovery. Never apply this rehearsal to an existing user cluster or shared database.

## Local evidence contract

The bounded rehearsal builds the current source into local images, records source and image identities, creates one isolated kind cluster, and verifies order, confirmed simulated-ticket and restricted analytics behavior. The completed bootstrap is recorded and disabled in steady desired state. API and worker replicas do not migrate the database.

An owned local Git repository records the known-good configuration, a deliberately failing reversible configuration and an actual revert commit. Git contains no credential values and has no remote. Local automation identity is explicitly synthetic; it is not human approval. Reconciliation reads the committed desired state and applies it through the existing Helm chart, only to this invocation's pinned kubeconfig/context/namespace. The user's working tree/history and other clusters are not targets.

The candidate changes configuration, retaining the same application image. The application must reject the bad authentication configuration rather than start with weaker authentication. Verify the new candidate's failure and identify its configuration/ReplicaSet; do not confuse an old healthy replica with successful promotion. The previous replica may remain available during this failed rolling update. Report sampled continuity separately; this is not proof of zero downtime or recovery from a complete outage.

After `git revert`, reconcile the restored committed configuration. Verify convergence and the actual running image identity of both API and worker, not only a Deployment desired field. Complete a fresh informational task on the recovered worker before ending the recovery timer. Recheck authorized order values, anonymous and role/object denials, restricted analytics, persisted ticket/action identity and no duplicate business effect. Check the schema revision and business-data fingerprint remain unchanged. Recovery time begins when the candidate failure is confirmed and ends only after these checks pass; the design target is at most 900 seconds. Preparation/build time, rollout-detection time and total run time remain separate from recovery time.

Local Docker image configuration IDs and runtime image IDs are recorded with their actual meaning. They are not an ECR registry manifest digest or a genuinely reviewed earlier binary. A single-image configuration rollback cannot establish compatibility with an arbitrary old executable. Do not claim the missing cloud/older-image gates passed.

## Exact local reproduction

Prerequisites: Docker Desktop running, the locked project environment, and existing checksum-pinned local kind/Helm tools. Use an ordinary shell in the repository root:

```bash
rollback_run="qa/n27-rollback-$(uuidgen)"
bash scripts/rollback-lab.sh --output "${rollback_run}"
```

The Bash wrapper loads the project tools. On macOS, `uuidgen` supplies a fresh directory name. Read the result from `"${rollback_run}/summary.json"` in the same terminal.

Use a new output directory for every intentional run. Existing results must remain intact. The command owns its fresh cluster, temporary credentials and port forwards; it removes only its resources. Retained image build cache is local storage, not a running paid resource. Do not run Docker prune or delete other resources as part of this command. Preserve first failures and diagnostic logs. Interruption must attempt owned cleanup, with unconfirmed cleanup left explicitly failed.

The separate migration proof uses an exclusively owned disposable PostgreSQL database, never a supplied shared target:

```bash
PYTHONPATH="backend:." .venv/bin/python -m app.db.rollback_proof --output "qa/n27-migration-$(uuidgen)"
```

This proof starts at the existing `0008_confirmed_tickets` schema and applies `0009_operational_metrics`. It checks pre-existing order/authorization behavior and data before/after, observes two concurrent upgrade attempts using the existing serialization lock, and records whether the additive function DDL executes exactly once. A subsequent head upgrade must be a no-op. A temporary observer belongs only to the disposable proof database; it is not a new production migration or instrumentation service. Reopening the application/service at the new schema must not reverse it.

The old-surface compatibility test is a bounded existing-contract proof, not execution of an independently reviewed older container. Historical migration files remain frozen. No downgrade, data restore, new schema revision or existing database migration is performed by the local rollback command.

## Preconditions for an actual cloud rollback

Before changing a real target, assemble its exact account/region/cluster/namespace, current release commit/manifest digest/configuration/schema, genuinely reviewed previous release, passing compatibility/security checks, current business smoke and approved execution authority. Resolve existing dependency/image/infrastructure findings and platform/reviewer gates. A local image ID or date is not an acceptable substitute.

Review an expand/contract compatibility matrix: previous application versus current schema, current application versus current schema, and outstanding durable jobs/checkpoint versions. Determine whether writes must be paused and whether the previous application understands persisted state. An incompatible old binary must not be promoted merely because it starts or its health endpoint returns 200.

Change the controlled GitOps desired-state repository to the reviewed previous immutable registry digest and compatible configuration through the authorized review path. Observe the actual managed reconciler's revision, synchronization and application health. An ad hoc `kubectl rollout undo` can be overwritten by reconciliation and is not durable GitOps rollback evidence. The local runner's explicit Helm application is a rehearsal substitute, not an installed or verified managed controller.

Recheck authorization, both workflows, idempotency, current schema, business-data preservation and redacted error/trace state before ending the recovery timer. Keep the original failed release, detection/recovery timeline, target identities, actual checks and remaining failures. Do not hide unsuccessful attempts or measure only Pod readiness.

## Database boundary and escalation

Application rollback does not automatically reverse migrations. Keep an additive compatible schema in place while restoring the application/configuration. A database downgrade may delete new data or remove safety constraints; it requires a separate exact target, impact analysis, backup/restore evidence, data-loss boundary and authorization. Restoration from backup is a different operation and belongs to its separately scoped rehearsal. Neither a successful application rollback nor a backup schedule proves recovery of lost rows.

If compatibility, ownership, source identity, credentials, cleanup or business validation is uncertain, stop the dependent operation and preserve evidence. Do not drop tables, reset a shared database, disable authorization, bypass review or lower the 900-second target to obtain a passing report. An unmet target is a recorded result.

## Mechanism references

Checked 2026-11-01 against primary documentation; installed tool versions are recorded by the actual rehearsal. [Git revert](https://git-scm.com/docs/git-revert) records reversal as a new commit. [Helm upgrade](https://helm.sh/docs/helm/helm_upgrade/) applies release chart/configuration changes; this does not itself prove managed GitOps convergence. [Alembic shared transaction connections](https://alembic.sqlalchemy.org/en/latest/cookbook.html#sharing-a-connection-across-one-or-more-programmatic-migration-commands) describes connection sharing used by the existing serialized migration runner. No dependency or tool version was upgraded from these pages.
