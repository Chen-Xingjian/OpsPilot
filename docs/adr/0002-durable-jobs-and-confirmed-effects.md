# ADR-0002: Durable jobs and confirmed local effects

- Status: `proposed_for_N02_owner_acceptance`
- Date: 2026-10-06
- Foundation: the accepted N01 bounded-agent and simulated-ticket scope.
- Decision owner: project owner. Design and implementation executor: Codex. Implementation technical reviewer: a genuine non-author human, pending appointment.
- Related: [architecture](../architecture.md), [threat model](../threat-model.md), [ADR-0001](0001-modular-monolith.md), Chinese reading version (owner-local material).

## Purpose and decision

An API restart must not erase accepted work. Use PostgreSQL durable jobs, database-time leases, a monotonically increasing fencing token, durable events and versioned graph checkpoints. The API creates the run and initial job atomically, returns `202` with `run_id`, and exposes persisted status/events. A worker claims bounded work using transactional row locks, renews its lease and recovers eligible expired jobs. Execution attempts are **at least once**; a checkpoint does not itself guarantee unique business effects.

The first write tool creates only a local simulated ticket. Protect its effect with a database transaction, unique constraints, content-bound confirmation and idempotency. This is an exactly-one **committed local mock-ticket effect per approved action**, conditional on successful authorized execution; a canceled, expired or failed action may produce zero tickets. This decision makes no exactly-once guarantee for a model call, an external service or real customer communication.

## Confirmation and effect contract

1. Before approval, persist the proposed action and canonical payload hash. Issue an opaque confirmation credential bound to actor, organization, run, action, canonical payload, expiry and originating session; keep the credential out of logs. The server defines canonicalization and refuses a changed payload.
2. The confirmation API uses a short transaction and the consistent order authority rows → run → grant/resume intent and scoped idempotency records. It rechecks active session, membership and object permission, then handles duplicates before deciding whether to enqueue: a committed duplicate returns the authorized original outcome under step 4; an identical pending retry returns the same run. A new resume requires `waiting_confirmation`, a valid actor/run/action/canonical-payload/expiry binding and no prior resume intent. It must never change `cancelled`, `failed` or `completed` back to queued. Create the unique intent, pending scoped idempotency reservation, job and run transition atomically, then return `202`; **the API does not create a ticket**. Enforce one durable resume intent per `confirmation_id`; its first idempotency key binds it, and another key while pending or consumed returns `409`, creating no second job. Job reclaims reuse this intent and job, not a second queue entry. Approval acceptance neither completes the business effect nor consumes the confirmation. A pending `action_results.ticket_id` may be null; a committed mock-ticket result must reference exactly one ticket.
3. In a short effect transaction, the worker locks/revalidates originating session and membership first, then the run, current job, confirmation grant and idempotency/action-result records in that consistent order. It rechecks active originating session, current membership/object permission, run cancellation, job owner, monotonically increasing fencing token and unexpired lease using database time. Authorization revocation and protected effects serialize on the same authority rows; validity is rechecked immediately before the effect. A read followed by an unrelated later write is insufficient, and a previously serialized committed effect cannot be retroactively revoked. No model/network call runs inside this transaction.
4. Under those locks, first check for a committed result. A retry with the same key and same payload returns the original outcome **only after current reauthorization**, without consuming an already consumed or now-expired grant again. Grant expiry prevents new effects, not retrieval of an authorized committed result. The same key with a different payload returns `409`. A new key for an already consumed approval returns a conflict and cannot create a second ticket. Access denial must not disclose another user's stored result.
5. When no committed result exists, require a valid unconsumed grant and validate or acquire the idempotency record. Commit the ticket, confirmation consumption, stored idempotency result, audit record and business outcome/event atomically. Enforce uniqueness on `confirmation_id` in the ticket/effect record, so a new idempotency key cannot replay one approval. Scope keys to the actor/organization and action, and bind them to the canonical payload.
6. A checkpoint update may lag the committed effect. On resume, reconcile the durable business outcome and consumed confirmation before re-executing a step. A crash after commit therefore produces the existing result; a crash before commit leaves no partial ticket, consumption, result or audit record. Graph-version incompatibility fails explicitly rather than guessing a resume path.

## Lease, cancellation and authority races

Claim/renew operations touch job rows only, finish their transaction, and release those locks before acquiring run/business locks. Business transactions lock authority rows first and consistently acquire run before job before grant/idempotency; never wait for a run lock while retaining a claim transaction's job lock. The current lease token is checked in the same transaction as the effect. A stale worker or expired lease cannot commit a new protected effect, public event or checkpoint. Checkpoint persistence needs the same fencing boundary or an adapter in the same transaction; an unfenced stock saver is insufficient. N15 must verify the concrete integration.

Cancellation serializes on the run lock. If cancellation wins, no later effect may commit. If the effect commits first, the existing ticket remains visible and cancellation cannot claim to undo it. It stops later work, with status/events reporting the committed outcome truthfully. A long model request may need cooperative cancellation; its cancellation signal is not proof that a remote call was never processed or charged.

Every protected resumed step rechecks the stored originating session and current authority. If that session expires or is revoked, terminate protected work with `AUTH_CONTEXT_EXPIRED`; a later browser login does not silently rebind the old run. Rebinding would require a separate, explicit design and fresh authority/confirmation analysis. Lease renewal alone never refreshes user authorization.

## Alternatives and consequences

| Alternative | Tradeoff and disposition |
|---|---|
| FastAPI `BackgroundTasks` or an in-memory checkpoint | Low setup cost, but process loss is not a durable completion contract. Use only for disposable work if introduced later, never as the accepted-job mechanism. |
| Checkpoints alone | Useful for graph progress, but cannot atomically fence a ticket write or consume approval; retain as recovery metadata alongside the business transaction. |
| A single global worker lock | Avoids some local races but limits throughput and does not prove safety after crash/restart; use scoped locks, uniqueness and fencing instead. |
| A separate broker initially | Can support richer routing, but adds infrastructure and dual-system delivery behavior. Defer until measured limits justify a new ADR. |
| Exactly-once external effects | A PostgreSQL commit cannot make an arbitrary remote write atomic. Real integrations would need their own idempotency/reconciliation or outbox protocol and explicit new acceptance scope. |

## Pending validation and revisit

N02 records the intended contract; no restart, concurrency, database or cancellation test has run for an implementation. Later implementation tests must cover same/different-key confirmation while pending and after commit, unique resume/job creation, key/payload conflict, optional ticket reference while pending and required ticket reference when committed, expired/revoked sessions, changed membership, confirm/cancel and cancel/effect ordering, forbidden terminal-state requeue, stale workers after reclaim, lease expiry, crashes before/after commit and checkpoint lag. Assert ticket counts, audit/result consistency and cross-user denial, not merely HTTP success. Revisit if database contention exceeds measured budgets, a graph migration cannot resume safely, or real external actions become an approved requirement.
