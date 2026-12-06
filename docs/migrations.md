# Database models and local migrations

N07 is the database-model/migration delivery node. It adds SQLAlchemy Core metadata, three frozen Alembic revisions, a verified synthetic importer, and real PostgreSQL integration checks. The running API/UI still reads the existing JSONL fixtures. No application database login, worker, ticket endpoint, vector search, or evaluation store is activated.

## Boundaries and source mapping

| Tables | Purpose and constraints |
| --- | --- |
| `fixture_imports` | One manifest SHA-256 digest per import; dataset version, source as-of and actual import time. A repeated import fails rather than overwriting data. |
| `organizations`, `users`, `memberships`, `customers` | Organization and owner relationships. Fixture actors map to users with no external identity subject; membership role/active/version are future authority inputs. |
| `orders` | Exact decimal money, region/currency/status/time checks, same-organization customer and owner membership. Source `owner_actor_id` becomes `owner_user_id`; IDs remain unchanged. |
| `policy_versions` | Document/version identity, organization, region, role ACL (access-control list), effective interval, source path and source content digest. Half-open intervals `[from,to)` allow adjacent versions; a GiST exclusion constraint rejects overlapping versions of a document. `btree_gist` supplies equality support. |
| `historical_tickets` | Frozen `synthetic_history` only. Source actor becomes user, and the order's organization/owner must match. These are not confirmed actions. |
| `sessions`, `agent_runs` | Hashed session credential, scope and run identity; unique organization/user/workflow/request key. A session and run cannot be attached to another owner. The originating session, owner, workflow and request identity cannot be rebound after run creation; status remains mutable. |
| `confirmations`, `resume_intents` | Grant binds run, owner, action, payload digest, credential digest and expiry. Immutable bindings; unique owner/action/idempotency key and one resume intent per grant. Approval may create a pending intent without consuming the grant. |
| `jobs`, `run_events`, `checkpoints` | Durable-task schema: scoped run links, lease owner/epoch/expiry, attempts, unique run event sequence, versioned checkpoints. No leasing worker or restart recovery is implemented here. |
| `tickets`, `audit_events`, `action_results` | One live simulated ticket per grant. A committed result requires same-scope ticket and audit links plus a run event. Deferred constraint triggers require consumption and the complete effect to agree at transaction commit. |

The importer validates `data/processed/n05`, captures and hashes every manifest source, checks manifest stability, then maps 2 organizations, 40 actors/users/memberships, 200 customers, 5,000 orders, 28 policy versions and 1,000 historical tickets in a single caller transaction. All source IDs, policy version/time/hash fields and order values are preserved. The 120 derived metric rows stay in the frozen file dataset and are still covered by its manifest; no redundant analytics/evaluation store is added. No sessions, grants, live tickets or action results are synthesized by importing history.

A caller must use `with engine.begin() as connection: import_fixtures(...)`. A duplicate or later constraint failure rolls back the entire import, including its manifest registration. Reproduction uses the existing frozen dataset, not regenerated or sealed evaluation items.

## What database integrity does and does not prove

Composite foreign keys reject cross-user/cross-organization relationships even if individual IDs exist. They do not authorize reads: future service queries must apply authenticated scope. Database superuser credentials are limited to the disposable lab; they are not a production application role.

The confirmation transaction contract is: lock and validate current authority, grant payload/expiry and worker lease; insert ticket, audit and event; set action result committed; consume grant; commit once. This node verifies the relational/atomicity part using a test harness. The future service must derive time from a trusted clock, verify the credential and payload, recheck session/membership revocation, enforce lease fencing, interpret idempotent retries and refuse arbitrary SQL. Stored digests and timestamps alone cannot prove user consent or live authority. Audit immutability/retention and production database roles are not established by this schema.

## Migration policy and compatibility

- `0001_business`: synthetic business foundation (8 tables), plus `btree_gist` extension.
- `0002_workflow`: additive workflow/effect schema (10 tables), immutability and deferred integrity triggers. Existing business rows remain unchanged.
- `0003_run_identity`: preserves the originating session and request identity on every run update, while allowing status transitions. It adds no tables and preserves populated `0002` rows. Its downgrade retains data but removes this safety boundary, so it is a controlled recovery action, not routine rollback.
- Historical DDL (data definition language) is frozen in `backend/migrations/sql/`; revisions do not import mutable current metadata. Change a released schema with a new revision.
- Run migrations as one independent release task **before** starting code that requires the new schema, never once per API/worker replica. `app.db.migrate` uses one transaction, a PostgreSQL transaction advisory lock, Alembic's revision table, 5-second lock timeout and 30-second statement timeout. Concurrent processes serialize; repeated head upgrades are no-ops. On failure the schema and revision roll back together. Timeouts fail visibly; retry only after diagnosis.
- The existing file-backed application needs no database revision and remains compatible with all three revisions. Future database-backed consumers must declare their supported revision before promotion. No deployment compatibility for unwritten consumers is claimed.
- `0002` downgrade drops **all workflow data** and triggers but preserves imported business rows; `0001` downgrade deletes business tables. Neither is a routine production rollback. The `btree_gist` extension remains installed to avoid removing a possibly shared extension. Empty application schema means no application tables, not an empty PostgreSQL extension catalog.
- Prefer expand/contract: add compatible schema, deploy compatible code, backfill/verify, remove old structures only in a separately approved destructive change. Shared/cloud migrations require target, exact revision, backup/restore evidence, compatible previous application and explicit authority; the local CLI intentionally cannot target those databases.

## Run the disposable local lab

Prerequisites: installed project tooling/dependencies from [DEVELOPMENT](DEVELOPMENT.md), a running local Unix-socket Docker engine (Docker Desktop on this Mac), and network access for the first pinned image pull. No shared database or cloud account is needed.

```bash
cd "$(git rev-parse --show-toplevel)"
bash scripts/db-lab.sh
```

Expect server version, imported counts (5,000 / 28 / 1,000), revision `0006_semantic_retrieval`, `Live tickets: 0`, then `Owned disposable database removed.` This command creates a temporary memory-backed container with random credentials and a dynamically assigned **loopback-only** port, performs the exercise and deletes its own container/volumes. It does not persist data or alter the running application. The pinned upstream pgvector image remains in Docker's local cache; image disk space is separate from database data. Credentials are never printed or written to a repository file.

For a hands-on SQL (Structured Query Language) session:

```bash
bash scripts/db-lab.sh --shell
```

At `opspilot_n07_local=#`, paste:

```sql
SELECT version_num FROM alembic_version;
SELECT count(*) AS orders FROM orders;
SELECT count(*) AS historical_tickets FROM historical_tickets;
SELECT count(*) AS live_tickets FROM tickets;
BEGIN;
UPDATE orders SET amount = -1 WHERE id = 'syn-order-000001';
ROLLBACK;
SELECT id, amount FROM orders WHERE id = 'syn-order-000001';
\q
```

Expect revision `0006_semantic_retrieval`, counts 5,000 / 1,000 / 0, a check-constraint error for negative money, successful rollback, and unchanged amount `1048.15`. After an SQL error, use `ROLLBACK` before further queries. `\q` exits and deletes the disposable lab. There is no browser URL for this node. Changing the disposable database does not change the file-backed page.

If Docker is unavailable, start Docker Desktop and retry; do not change the Docker target to a shared host. Port allocation is automatic. A first pull may take minutes; a failed pull cannot count as a database test pass. If interrupted with Ctrl-C the Python context normally cleans up. Creation timeouts, nonzero exits and Ctrl-C trigger recovery by preassigned unique name and a per-invocation ownership label; cleanup targets the originally verified engine and never masks the original failure. A killed process or unavailable daemon can still prevent cleanup. For a force-killed process, inspect `docker ps -a --filter label=opspilot.scope=n07-disposable`, identify the exact interrupted lab container, and remove only that disposable ID with `docker rm -fv <container-id>`. Never use broad prune commands. Docker Desktop itself stays running.

## Checks and explicit migration entry point

```bash
bash scripts/check-db.sh  # Required real PostgreSQL tests; cleans up its container.
bash scripts/check.sh     # Existing checks plus mandatory database integration tests.
```

Tests cover empty/repeated/concurrent migrations, current metadata agreement, prior-data preservation, destructive local downgrade/re-upgrade, transactional DDL failure, importer rollback, provenance, overlap/currency/ownership checks, grant binding/expiry/key reuse, incomplete effects, failure/retry and duplicate concurrent commits using distinct ticket/audit/event IDs. Upgrade, workflow downgrade and re-upgrade compare all eight business tables, including policy provenance and historical ownership; separate checks compare imported policy/history fields with the frozen source. Originating-session rebinding, identity immutability and populated `0002` upgrades are also exercised. They cannot silently skip without Docker. CI uses the existing required application check entry point and therefore also requires Docker; local success is not a remote CI result. No container vulnerability scan or production performance benchmark is claimed. Python/JavaScript dependency audits remain required.

For a deliberately provisioned isolated local database only, supply `OPSPILOT_DATABASE_URL` privately (driver `postgresql+psycopg`, host `127.0.0.1`, database prefix `opspilot_n07_`, no URL query parameters). With the project environment and `PYTHONPATH=backend:.`, invoke `python -m app.db.migrate upgrade head`. An explicit local destructive reset uses `downgrade <revision> --allow-local-reset`. Never include a credential URL in logs or a command saved to shell history. The beginner lab manages this automatically. Actual driver `hostaddr` and port are supplied explicitly, so ambient `PGHOSTADDR`/`PGPORT` cannot redirect the migration. Docker context precedence is resolved before verification, and every command (including SQL shell and cleanup) pins the verified local Unix socket even if the active context later changes.

References: [Alembic shared transactional connection](https://alembic.sqlalchemy.org/en/latest/cookbook.html#sharing-a-connection-across-one-or-more-programmatic-migration-commands), [PostgreSQL advisory locks](https://www.postgresql.org/docs/18/explicit-locking.html#ADVISORY-LOCKS), [PostgreSQL constraints](https://www.postgresql.org/docs/18/ddl-constraints.html).

## Authentication expansion

`0004_auth_sessions` adds one-use `login_attempts` and nullable `sessions.csrf_hash`; that revision has 19 application tables. Existing migrations 0001–0003 remain byte-for-byte frozen. Legacy sessions with no CSRF hash are rejected by the authentication service and require a fresh login. Downgrading to 0003 removes pending logins and CSRF hashes; re-upgrade requires new login and cannot restore session authorization. Use only disposable local rollback tests here. Shared execution, backup and release review remain separate. See [authentication](authentication.md).


## Policy retrieval expansion

`0005_policy_retrieval` adds pgvector 0.8.7, `retrieval_indexes` and `policy_chunks`; that revision has 21 application tables. Migrations 0001–0004 remain frozen. The disposable image is pinned to the upstream pgvector image digest with PostgreSQL 18.6. Existing incompatible extension versions fail explicitly. Downgrade removes the two retrieval tables and keeps the extension to avoid removing another consumer’s dependency. No shared migration was performed. Use `bash scripts/retrieval-lab.sh` for the isolated import, repeat-import and scoped search rehearsal; [retrieval](retrieval.md) explains the lexical baseline, citations and limits.


`0006_semantic_retrieval` adds independent 384-dimensional semantic index/vector
tables, taking the current head to 23 application tables without changing the
256-dimensional lexical rows. Its downgrade removes only the semantic tables.
Round-trip verification checks that the original 84 lexical chunks/index and query
results survive. The old migration files remain unchanged. Existing running labs
are not migrated by this development step; only new owned labs use the new head.
See [retrieval](retrieval.md) for explicit model setup and the isolated comparison.

## N15 runtime storage

Revision `0007_durable_agent` adds bounded, versioned `agent_runtime` records and the queue-claim index. Existing runs/jobs/authority/effect tables and the six prior migrations remain intact. Jobs without a matching runtime are not claimed. Fresh local labs now apply this head; existing running databases are not automatically migrated. See [durable workflows](agent-workflows.md).


## Eighth additive revision: confirmed-ticket drafts

`0008_confirmed_tickets` adds immutable, scoped `ticket_drafts`, an index enforcing one current draft per run, and a one-way supersession trigger. Existing confirmation/intent/job/ticket/audit/result foreign keys and unique constraints remain in force. Earlier migration files and frozen fixture imports are unchanged. Fresh owned labs upgrade to this head; this increment does not migrate running owner labs, shared targets or a deployed environment. Downgrade removes the new draft table/function in isolated tests only; operational data rollback is not authorized by this local proof.


## Ninth additive revision: bounded analytics

The current N17 (development unit 17) head is `0009_operational_metrics`, after `0008_confirmed_tickets`. Earlier head references above describe those historical increments. The ninth revision adds only the fixed `public.opspilot_service_metrics(text,text,date,date,date,date)` function; it adds no application table and leaves earlier revisions and fixture bytes unchanged. The function derives live session scope, checks bounded windows and provenance, returns aggregate counts plus a scoped fingerprint, uses a fixed safe search path/UTC and revokes public execution.

The disposable analytics lab separately provisions a random, restricted LOGIN with function execution only and removes it on exit. Migration does not persist credentials or provision a production application reader. Downgrade removes this function only in explicitly authorized isolated reset tests; it is not a shared-database rollback instruction. Fresh labs apply the new head; running labs are not silently migrated. Follow [analytics](analytics.md) for exact local startup, privilege boundaries and cleanup.
