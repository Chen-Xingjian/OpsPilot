# Confirmed simulated tickets

The N16 increment adds one controlled action, `create_mock_ticket`, to the existing order-support workflow. It creates a local database record with no real refund, payment, order mutation, customer message or external service write. A model cannot approve it. Idempotency means one result for the same confirmed action and request key; it is not a rule forbidding every future follow-up on the same order.

## Persisted contract

Migration `0008_confirmed_tickets` adds `ticket_drafts`. Existing migrations and frozen synthetic fixtures are retained. Each draft stores an exact typed payload, evidence/ruleset binding, actor/organization/run scope, confirmation reference and creation time. Its payload contains the owned order ID, fixed category `delivery_follow_up`, and an exact one-line summary of 1–500 characters. Outer whitespace and control characters are rejected instead of silently rewriting approved text. The summary is durably stored in the draft; a ticket reaches that immutable summary through its unique confirmation reference. It is not inferred from a model response or browser memory.

Draft identity, content and evidence are immutable under a database trigger. A newer preview supersedes the old draft and grant, with at most eight previews per run. One current draft per run is enforced by a partial unique index. Confirmation hashes bind the schema, action, originating session, actor, organization, run, draft ID, exact payload and evidence. Only a hashed random credential is stored; the plaintext credential is returned once to the authorized preview caller and subsequently sent in a header. It must not appear in URLs, logging, tracing or browser persistent storage.

The preview binds the deterministic ruleset version, authorized citation IDs and material snapshot fingerprint. Preview, confirmation admission and worker execution take bounded shared locks over the policy, paragraph and index corpus and re-read current authority, order and applicable source evidence. A changed material snapshot or newly ineligible order cannot use the old approval. Prepare a new preview while the run still awaits confirmation; a terminal failed run requires a new run and new explicit approval. A matching already-committed replay reads its existing result instead of attempting a new policy decision or new effect.

## HTTP surface

All routes are under `/api`, require a current server session and originating-run authority, and use no-store responses. POST requests also require the exact application Origin and current `X-CSRF-Token`. Request bodies, unknown/duplicate query fields and duplicate confirmation headers are rejected. No browser actor, organization, action name, policy clock or arbitrary tool name is accepted.

| Route | Accepted input | Durable meaning |
| --- | --- | --- |
| `POST /agent/runs` | Existing `order_id`, `q`, `request_key` | Creates/reuses the bounded read-only eligibility run; no approval |
| `POST /agent/runs/{run_id}/draft` | Query `category`, `summary` | Requires `waiting_confirmation`; returns exact preview, draft/hash, expiry and one secret credential |
| `POST /agent/runs/{run_id}/confirm` | Query `draft_id`, `payload_hash`; headers `X-Confirmation-Token`, `X-Idempotency-Key` | Returns 202 after one durable intent/pending result/job, or 200 for the same committed result |
| `GET /agent/runs/{run_id}/action` | No query or body | Returns proposal, queued, running, committed, failed or cancelled and a ticket ID only for a committed result |
| `POST /agent/runs/{run_id}/cancel` | Existing CSRF/Origin contract | Prevents remaining work when cancellation wins; preserves completed outcome if effect won |

The versioned response is `mock-ticket-v1` and always labels this action `simulation: true`. Queued means accepted for processing, not completed. Safe errors distinguish invalid input (422), wrong capability (403), unavailable object (404), conflicting draft/key (409), expired unconsumed approval (410), capacity (429), lost identity (401) and unavailable dependencies (503). A completed read-only workflow with no eligible action is projected as no successful action result, never as a created ticket.

## Atomicity, retries and recovery

The confirm transaction locks authority and run, then the exact draft/grant and idempotency records. It creates one immutable resume intent, one pending action result and one effect job, and queues the run in one commit. The first scoped idempotency key is bound permanently to that grant. Matching pending repeats return the same queued action. Different keys, changed payloads, superseded drafts and terminal-run resurrection fail. Matching committed repeats return the existing ticket even after grant expiry or consumption, but still require current authorization and the original valid credential/binding.

The worker claims with the existing short PostgreSQL lease transaction. Its effect transaction revalidates originating authority and locks run, job, draft, grant and result in a consistent order. It checks the live worker/lease epoch, cancellation, immutable input/version/budget, credential binding, expiry, current order and deterministic eligibility. It writes the ticket, grant consumption, matching audit, action result, public event, checkpoint, run completion and job completion atomically. After writes, the worker repeats the fresh snapshot and checks the next authorized policy validity boundary against final database time, along with session, lease and effect deadlines. No decision may rely on a snapshot whose policy interval already changed. The public event contains a safe outcome code; detailed grant credentials, source content and summary are not public events.

No network/model call occurs inside the effect transaction. The single database action consumes one step and bounded payload context units atomically with success. Rollback leaves no consumed effect step, but job attempt counts survive reclaim. Existing run step/context counters are never reset. The graph's original execution deadline is retained; waiting for a human does not reuse expired context. Explicit approval creates a separate effect window bounded by the earlier of the grant's five-minute expiry or 120 seconds after intent creation. The existing eight-step, three-attempt, ten-second lease and context caps remain applicable.

A process killed before commit leaves no ticket, consumed grant, audit or committed result. After natural lease expiry a new worker can execute the same intent. A process killed after commit leaves the complete stored outcome; another worker does not duplicate it. Cancellation and revocation serialize on the same run/authority boundaries. Later cancellation cannot claim an already-created ticket never happened. This is an atomic local database invariant, not distributed exactly-once execution for external systems.

## Local reproduction

With Docker Desktop running, from the repository root:

```sh
bash scripts/workbench-lab.sh --worker --port 9643
```

Open the printed HTTPS workbench URL, enter the account page, sign in once, and open the workbench. Use `syn-order-000101` and `Why is my delivery delayed?`. Prepare a simulated follow-up, preview an exact summary, then explicitly confirm. Keep the displayed run ID. The committed view must show a saved `ticket-...` ID. Reload and check the saved run ID to recover that same outcome. A changed summary clears the old preview. No ticket is created by preparation/preview alone. Closing a tab does not cancel queued work; use the cancellation control and check its saved outcome.

Ctrl+C stops/reaps the lab-owned worker before removing its database and certificate. Default workbench startup without `--worker` remains API-only. No existing user lab is replaced and no shared database is migrated.

The actual pre/post-commit process-death rehearsal is separate:

```sh
bash scripts/ticket-lab.sh --output qa/n16-ticket-recovery.json
```

The output path must be new so first results are preserved. Both scenarios kill a separate worker process, check real database facts and recover the same action. The report records per-scenario progress/failure and independent owned-container cleanup confirmation. Tests also cover concurrent submissions/workers, stale claims, wrong actor/session, revocation, material changes, grant tampering/expiry, budget/version failure and endpoint validation. Run `bash scripts/check.sh` for application regressions and `bash scripts/test-browser.sh --config playwright.tickets.config.ts` for the real synthetic browser journey. The two fault scenarios execute inside the database suite as well; repeated functional checks are not independent evaluation samples.

Live identity, real-model quality, production deployment, genuine non-author human review and owner acceptance remain separate evidence. The local read-only [MCP adapter](mcp-tools.md) cannot execute this action.
