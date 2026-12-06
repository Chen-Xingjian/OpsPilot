# Isolated database restore and confirmed-task resumption

This runbook covers a fresh local synthetic rehearsal and the separate prerequisites for a real cloud recovery. It does not authorize replacing an existing database. A configured backup schedule, a successful dump command or a healthy server is not evidence that business state can be restored.

## Scope and trust boundary

The local runner owns three separately labelled PostgreSQL containers: the synthetic source, a failed-restore target and the successful isolated target. It accepts a fresh output path, not a database URL, container identifier, existing backup or arbitrary command. Only the pinned local Unix-socket Docker engine is allowed. The existing default disposable-database contract remains compatible; N28 purpose labels distinguish this invocation's resources. Cleanup must verify exact ownership before deletion and report any unconfirmed cleanup as a failure. Existing workbench databases, user containers, shared storage and global caches are not cleanup targets.

Use only the archive created from this invocation's fresh source. PostgreSQL restore can execute definitions chosen by the source administrator; an untrusted dump is executable input. Local content hashes establish identity and transfer integrity, not trustworthy provenance of an arbitrary external backup. The source and targets use the pinned PostgreSQL/pgvector image and matching in-container dump/restore tools. This logical backup does not verify RDS snapshots, point-in-time recovery, cluster roles, cloud grants, object storage, encryption-key recovery or an older application image.

## Reproduction

Use an ordinary terminal in the project root, with Docker Desktop running and the existing locked environment prepared under [development setup](../DEVELOPMENT.md):

```bash
restore_run="qa/n28-restore-$(uuidgen)"
bash scripts/restore-lab.sh --output "${restore_run}"
```

The Bash wrapper loads the project tools. On macOS, `uuidgen` supplies a fresh directory name. Read the result from `"${restore_run}/summary.json"` in the same terminal.

Use a new output directory for an intentional later run; never erase or overwrite first evidence to get a better result. The command creates its own synthetic source and targets, records actual tool/source identities and writes private sanitized reports. It does not require starting a workbench page or editing a database manually. An existing or invalid output must be refused before workload execution. Interruptions attempt owned cleanup; inspect the actual report rather than assuming cleanup succeeded.

## Backup, failure and recovery sequence

1. Migrate a fresh owned source to the existing head and import the unchanged synthetic fixtures. Add a proof-only timestamp-marker table inside this disposable database; it is not a production migration. Prepare two distinct persisted confirmed-action scenarios: a committed action whose worker was killed after commit, and an action whose worker was killed before commit. Preserve the actual process outcomes and natural lease behavior.
2. Quiesce source workers/writers and capture a deterministic table inventory: counts, ordered row hashes, relationships, schema identity and latest relevant timestamps. Record an acknowledged pre-backup marker. Run a real custom-format `pg_dump` in the source container; the invocation-controlled, quiescent source makes the reference inventory comparable with its consistent snapshot. Record archive hash, size, tool version, source identity and timing, without saving credentials or raw row content in the report.
3. After the backup completes, acknowledge one deliberately later marker write. It should be missing from the restored backup. This exposes a real, bounded data-loss window rather than claiming zero loss from a recent backup.
4. Start the recovery timer immediately before removing the owned source. The old writer is unavailable before restored work resumes. Attempt a deliberately invalid archive restore into a separate new empty failure target with single-transaction/error-stop semantics; retain the nonzero outcome and check no partial user tables survived. Remove only that target after recording its outcome. This failed attempt and its cleanup count toward recovery time.
5. Create a different empty owned target and restore the original archive using `pg_restore --single-transaction --exit-on-error --no-owner`. Do not use `--clean` or point the command at an existing database. Preserve access privileges from the archive. Validate restored counts, hashes, relationships, timestamps and effective database privileges against the pre-backup inventory before task execution legitimately changes data. Check the pre-backup marker exists and the later marker is absent. Check authorized business reads and anonymous/role/object denials.
6. Recreate in-process business/session service objects and start fresh worker processes against the restored target. This is not a separate HTTP API-server restart proof. Resume the pending confirmed action, preserve the already-committed result and replay confirmations. Each scenario must have exactly one matching ticket, audit, consumed confirmation and action event; the two scenarios together have two tickets. A returned success message is insufficient. Compare the direct database facts and stable committed identifiers, then stop the recovery timer.
7. Delete the run-owned raw backup and invalid copy, remove owned temporary databases, and retain the sanitized protocol/results/failure/cleanup evidence. Source drift, mismatched data, duplicate effects, unavailable tools or unconfirmed cleanup remain failures.

The original integrated run exposed PostgreSQL18 rewriting nine simple enum checks from an array-level `character varying` to `text[]` cast into equivalent per-element text casts during dump/restore. Preserve both raw constraint definitions. Comparison may canonicalize only those two strictly parsed simple enum shapes while retaining the exact column, ordered allowed values and cast types. All unknown expressions remain exact comparisons; changed values, columns, operators, types, relationships or validation state must fail. Row hashes and timestamps remain exact. This correction does not waive a changed business rule; the failed first run stays archived.

Preserve local ACLs (access control lists); do not pass `--no-privileges` to dump or restore. The metrics function intentionally revokes PUBLIC execution, while PostgreSQL grants function execution to PUBLIC by default. Omitting ACL restoration would lose that protection even if the application-level denial checks still passed. Compare effective grants using role names and default ACL semantics, and check function ownership, security-definer mode and configuration; explicitly reject restored PUBLIC execution of the metrics function. This invocation uses only known built-in local roles. Cloud/custom role definitions, memberships and current revocations remain separately unverified and must be provisioned/reconciled before an actual restore.

## Recovery measurements

The design targets remain RPO at most 86,400 seconds (24 hours) and RTO at most 3,600 seconds (60 minutes). Record actual seconds and every declared attempt; do not lower thresholds or select only a faster attempt after observing results.

RPO (recovery point objective) concerns the amount of recent data that recovery can lose. This rehearsal measures the age of a verified restorable, acknowledged pre-backup marker at the simulated incident, and explicitly demonstrates the missing post-backup marker. A database row timestamp is not automatically a PostgreSQL commit timestamp; record insertion and successful acknowledgement boundaries with their actual meanings. This conservative synthetic watermark is not a guarantee about continuous production backups, all transaction commit times or zero data loss.

RTO (recovery time objective) concerns elapsed recovery time. Measure monotonically from source-loss initiation through failed-restore attempt/cleanup, successful-target provisioning, restore, complete data/business checks and confirmed-task resumption. Record backup/setup duration separately; service health alone does not stop the timer. Cleanup after verified recovery is reported separately and still must succeed for the overall local run to pass.

## Backup purpose, access and retention

| Item | Local rehearsal policy | Real environment prerequisite |
| --- | --- | --- |
| Purpose | Prove recoverability of synthetic state and non-duplicating task resumption | Approved business recovery scope and data-loss boundary |
| Holder | Local executing account/process, with invocation ownership | Named operational owner, custodian and reviewer remain required |
| Access | Run directory0700, raw artifact0600; no upload/publication; content restricted to synthetic state | Approved storage ACL/IAM, encryption and key-recovery access, access review |
| Raw expiry | End of this invocation, including failure/interruption cleanup; inability to delete is reported | Explicit retention/expiry and legal/business obligations before execution |
| Deletion boundary | Exact owned raw backup/corrupt-copy files and labelled owned temporary containers | Exact authorized snapshots/targets; preserve approved source/retained backups |
| Evidence | Retain hashes, counts, timestamps, failures and cleanup records locally under the existing evidence policy | Approved redacted evidence retention and residual-cost inventory |

File permissions are not encryption. Raw backup deletion is not a claim of forensic secure erasure. Do not invent a permanent cloud holder, retention date, billing result or notification destination. No scheduled backup, cloud resource or external notification is created by this runner.

## Conditions before an actual recovery

Identify the exact account, region, database, backup identity and freshness, compatible application/schema, owner, access/key permissions, retention and execution authority. Restore into an approved isolated target first; verify data and business invariants before any promotion. Keep the original failed target and relevant failures until evidence and retention obligations are resolved.

Fence the old writer and reconcile current authorization before reopening work: restoring a database can resurrect old sessions, permissions or confirmation state. Local denial tests prove the synthetic restored snapshot's policy, not current production revocations. Real identity/session invalidation, policy reconciliation and write reopening need their own verified plan.

Persisted action deadlines, confirmation expiry and current authorization remain enforced. A60-minute recovery target does not extend a shorter authorization lifetime: expired, revoked or changed-context work must fail closed and obtain fresh valid user confirmation when appropriate. Never rewrite stored deadlines to make recovery pass.

A local atomic mock-ticket action is not an external payment/email guarantee. Effects completed outside the database after the backup may be absent from restored idempotency state; reconcile with the authoritative external system before replay. Do not claim exactly-once external execution from this rehearsal. Shared/cloud restore, production cutover, database downgrade and source destruction require their own exact target-specific authority.

## Mechanism references

Verified against the PostgreSQL18 primary documentation on2026-11-01: [pg_dump](https://www.postgresql.org/docs/18/app-pgdump.html) describes consistent logical backups and custom archives; [pg_restore](https://www.postgresql.org/docs/18/app-pgrestore.html) documents transaction/error behavior, ownership options and executable-backup trust. [Array constructors](https://www.postgresql.org/docs/18/sql-expressions.html#SQL-SYNTAX-ARRAY-CONSTRUCTORS) document the equivalence of an array cast and element casts used by the narrowly scoped enum comparison. [Privileges](https://www.postgresql.org/docs/18/ddl-priv.html) describes default PUBLIC function execution and explicit revocation, motivating preservation and effective ACL comparison. Actual installed tool/image versions are recorded by the rehearsal. No dependency or image upgrade is inferred from these references.
