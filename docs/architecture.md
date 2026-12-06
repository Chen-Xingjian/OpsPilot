# OpsPilot architecture and interface baseline

Originally prepared for N02, 2026-10-06; living guidance updated 2026-10-14. The frozen N02 design has owner acceptance; subsequent guidance is not retroactively part of that snapshot. N01 fixes product scope. Sections below describe the target architecture, not a claim that every layer exists. The implemented startup subset is specified in [local-slice.md](local-slice.md), with subsequent [authentication](authentication.md) and [authorization](access-control.md) additions. No live-model/cloud compatibility, runtime security or performance result is established by this document. Owner reading version: Chinese architecture (owner-local material).

## Current local implementation status, 2026-11-02

The original diagrams and future-tense sections below describe the selected target and retained design reasoning. The current local implementation is larger than the original startup slice. The FastAPI **Backend for Frontend (BFF)** and React workbench now include PostgreSQL-backed sessions and authorization, lexical evidence, deterministic policy explanations, a bounded LangGraph worker, explicit confirmed mock-ticket transactions and scoped aggregate analysis. Their executable contracts are [workbench](workbench.md), [answers](answers.md), [durable workflows](agent-workflows.md), [mock tickets](mock-tickets.md) and [analytics](analytics.md).

A separate trained semantic/BM25/fusion comparison and a local read-only Model Context Protocol adapter exist; they are not replacements for the web evidence contract or main orchestrator. The optional LangChain model adapter is implemented and default-disabled. Local browser identity remains synthetic; real Cognito and model outcomes require their own evidence. See [retrieval](retrieval.md) and [MCP](mcp-tools.md).

Owned local container, performance, rollback and restore rehearsals also exist; their results do not turn the cloud target into a deployed system. Cloud identity/network/model compatibility, current release findings, remote governance, genuine human review and owner acceptance retain separate gates. Use the [claim-to-evidence map](portfolio-evidence.md) for exact historical measurement scope, [README](../README.md) for current startup and [demo](demo.md) for the prepared presentation. This addendum does not rewrite frozen earlier design acceptance or claim personal competence.

## 1. Context and trust boundaries

```mermaid
flowchart LR
    Browser[Untrusted browser] -->|Same origin HTTPS| Edge[ALB and static frontend]
    Edge -->|API routes| API[FastAPI BFF]
    Browser -->|Login redirect| IdP[Cognito]
    API -->|Code exchange and token validation| IdP
    API -->|Scoped queries and durable submission| PG[(PostgreSQL and pgvector)]
    Worker[Worker and bounded LangGraph] -->|Claim and fenced persistence| PG
    Worker --> Tools[Deterministic tool services]
    Tools -->|Scoped reads and transactional mock writes| PG
    Worker --> Adapter[Model adapter]
    Adapter -->|Minimal authorized context| Model[Bedrock model boundary]
    Ingest[Controlled ingestion] -->|Published provenance and index| PG
    Ingest -->|Private source objects| S3[Private S3]
    API --> Obs[Redacted logs metrics traces]
    Worker --> Obs
    PG -->|Scoped persisted events via API| API
    API -->|Sanitized SSE or polling| Browser
```

- **TB01 browser → BFF:** browser IDs, tenant fields, prompts, cookies and confirmation payloads are untrusted inputs. Authentication establishes identity; server authorization separately determines permitted objects and operations. UI hiding is not authorization.
- **TB02 BFF/worker → database/tool:** an immutable internal `ActorContext` is derived from current session and membership, never deserialized from model/browser scope claims. Queries bind actor, organization and object predicate. Recheck session/membership and authorization at every protected step and before every side effect; deny if the authority service/database cannot establish current access.
- **TB03 documents/model → application:** retrieved text, model output and tool arguments are data. They cannot grant privileges, construct SQL, select arbitrary tools/URLs or assert completed actions. Validate schemas and domain rules server-side.
- **TB04 application → model/storage/telemetry:** send the minimum already-authorized context. No cookies, identity tokens, credentials or unnecessary customer identifiers. Validate citations against actual retrieved chunks; redact before logs, events, traces and browser telemetry leave the boundary.
- **TB05 delivery/admin/evaluator → runtime:** business identity, deployment identity and evaluation identity are separate. CI untrusted PR jobs have no deployment secrets; the ordinary repository/agents cannot read sealed items or gold. See [ADR-0003](adr/0003-identity-data-and-cloud-boundaries.md).

## 2. Deployment and release design

```mermaid
flowchart TD
    Local[Local Compose then kind] -->|Same application design| Images[Frontend image and one backend image]
    Repo[Reviewed repository] --> CI[Checks and image build]
    CI -->|Immutable digest| ECR[ECR]
    Repo -->|Reviewed environment manifest| GitOps[GitOps]
    GitOps --> Argo[Managed Argo CD]
    ECR --> EKS[EKS Auto Mode in Singapore]
    Argo --> EKS
    ALB[Public ALB HTTPS and ACM] --> Static[NGINX static frontend]
    ALB --> API[API deployment]
    EKS --> Static
    EKS --> API
    EKS --> Worker[Worker deployment same backend image]
    API --> RDS[Private RDS PostgreSQL pgvector]
    Worker --> RDS
    Worker --> Bedrock[Model adapter to validated model route]
    Worker --> S3[Private S3 scoped access]
    API --> Secrets[Scoped runtime identity and secrets]
    Worker --> Secrets
```

This is the existing selected AWS `ap-southeast-1` route, not a provisioned deployment. N04 must prove exact version/model/region/Identity Center/managed-Argo/ingress compatibility and estimate costs before paid execution. A region label does not establish data residency: cross-region inference requires an explicit route decision. N21/N22 implement authorized infrastructure and delivery later. No Terraform, Helm, CI or release configuration is added by N02.

Public ingress terminates HTTPS and routes frontend and API on one origin. RDS has no public client path; application identity and security groups restrict database access. Ingress, proxy buffering, heartbeat, idle timeout and reconnect behavior for SSE need actual later tests. API and worker are separate processes using the same backend image and modules; only worker claims jobs. Model credentials stay server-side. Liveness tests the process; readiness represents required local dependencies, not a constant success or an unbounded provider call.

Release identity links source commit, image digest, migration schema, graph, prompt, model, embedding/index and configuration versions. A rollback selects a compatible digest; it does not undo database writes. Expand-contract migrations and isolated restore validation remain N27/N28 requirements. Owner budget/account/retention, real reviewer and platform enforcement remain registered future gates.

## 3. Layer ownership and interfaces

Owner approves architecture/scope; Codex implements the following layers in their scheduled nodes; a real eligible non-author reviews implementation when required. No unappointed person is assigned here. [Canonical layout](REPOSITORY_LAYOUT.md) is the only directory authority.

| Planned path | Owns / provides | Must not do | Main future nodes |
| --- | --- | --- | --- |
| `frontend/src/features/{auth,orders,analytics,review}` | English UI; action preview; loading/unknown/failed/completed states | Store model/identity tokens in browser storage, enforce sole access control or report queued work complete | N06, N11, N17 |
| `backend/app/api` | HTTP parsing, bounded schemas, CSRF, request IDs and explicit error mapping; calls domain services | Execute arbitrary model SQL or implement a second worker | N03, N08–N17 |
| `backend/app/auth` / `authz` | BFF session, membership/role checks and `ActorContext` object predicates | Trust client `org_id`, role or opaque ID as authority | N08–N09 |
| `backend/app/orders`, `policies`, `retrieval`, `answers` | Scoped order facts; published/versioned policy retrieval; validated citations and abstention | Read all tenants then filter only final text; treat prose as commands | N10–N14 |
| `backend/app/agent` and `worker` | Bounded graph, scheduling, leases, fences, recovery and versioned checkpoints | Hold DB transactions across model/network calls; create tickets outside domain transaction | N15–N16 |
| `backend/app/tools`, `tickets`, `analytics` | Typed allowlisted tools, confirmed atomic mock write, reviewed parameterized read-only metrics | Real refund/message/payment, arbitrary SQL, bypass service authz | N15–N17 |
| `backend/app/db` | Connection roles, transaction boundary, constraints and migrations | Share owner/superuser role with analysis | N07, N16–N17 |
| `backend/app/observability` | Redacted request/run/attempt/event correlation, outcome and resource metrics | Log raw sessions, token-bearing URLs, full prompts or sealed cases | N19, N23–N26 |
| `data`, `evals`, `infra`, `tests` | Versioned synthetic data, dev/validation, approved delivery and verification | Store sealed raw data under ordinary implementation access | N05, N18–N34 |

Illustrative internal contracts (design, not importable code): `ActorContext(actor_id, org_id, session_id, membership_version, request_id)`; `ToolCall(name, validated_args, actor_context, run_id)`; `JobClaim(job_id, worker_id, lease_epoch, lease_until)`; `EvidenceRef(document_id, version, chunk_id, effective_scope)`; `ModelResult(validated_output, usage, provider_request_id, error_class)`. Public payloads cannot supply authoritative internal fields.

The tools are `get_order`, `search_policy`, `get_service_metrics`, `draft_ticket`, `create_mock_ticket`. Only the final tool performs a local mock write, using the transaction in section 6. Analytics accepts an allowlisted metric name and bounded dates/dimensions; it uses a read-only DB role, bound parameters, statement timeout and row/result-size limits. Values involving money use Decimal and explicit currency; empty data is not zero evidence of success.

The startup server/build/check commands now exist in [DEVELOPMENT.md](DEVELOPMENT.md). N07 local database migration and lab commands now exist in [migrations](migrations.md). The optional identity command and boundaries are in [authentication](authentication.md). Real identity and live-model proof remain outstanding; local durable-worker implementation and rehearsal are now documented in [durable workflows](agent-workflows.md). Do not infer cloud deployment from the target diagram.

## 4. Identity, data and entity ownership

Cognito authorization-code login uses PKCE, state and nonce and validates signature with permitted algorithms and issuer/audience/expiry under the eventual verified provider contract. BFF retains identity tokens server-side and issues an opaque Secure, HttpOnly, appropriately SameSite session cookie; PG stores a session hash, expiry and revocation. Mutating requests require session-bound CSRF protection plus origin checks; GET cannot mutate domain state. Logout revokes the shared session. Native same-origin event delivery uses the cookie, not a URL access token.

Every run stores its originating session ID, actor and org. Expired/revoked session or removed permission stops protected work with `AUTH_CONTEXT_EXPIRED`/`FORBIDDEN`; no automatic rebinding to another session. User starts a new authorized run. Recheck before each tool/model step, at effect commit and at each event batch/heartbeat. Close expired streams and reauthorize reconnect and cursor against the requested run. Previously returned data/provider context cannot be recalled; document that limit and never claim logout reverses a committed ticket.

```mermaid
erDiagram
    USERS ||--o{ MEMBERSHIPS : holds
    ORGANIZATIONS ||--o{ MEMBERSHIPS : contains
    USERS ||--o{ SESSIONS : opens
    ORGANIZATIONS ||--o{ ORDERS : scopes
    USERS ||--o{ AGENT_RUNS : owns
    SESSIONS ||--o{ AGENT_RUNS : authorizes
    AGENT_RUNS ||--o{ JOBS : schedules
    AGENT_RUNS ||--o{ CHECKPOINTS : records
    AGENT_RUNS ||--o{ RUN_EVENTS : emits
    AGENT_RUNS ||--o{ CONFIRMATIONS : proposes
    CONFIRMATIONS ||--o| TICKETS : creates
    CONFIRMATIONS ||--o| RESUME_INTENTS : queues
    RESUME_INTENTS |o--|| JOBS : resumes
    TICKETS |o--|| ACTION_RESULTS : identifies
    POLICY_DOCUMENTS ||--o{ CHUNKS : versions
    AGENT_RUNS ||--o{ AUDIT_EVENTS : audits
```

| Entity group | Planned invariants and boundaries |
| --- | --- |
| Sessions/memberships | Hash opaque session handle; server actor/org membership and role; expiry/revocation; membership updates coordinate with effect authorization locks |
| Orders/order_events | Composite org/object ownership validation; explicit UTC timestamps, currency and deterministic state; IDs are not access grants |
| Policy_documents/chunks | Source/version/region/effective interval/published state/ACL and embedding version; both BM25 and vector candidate generation constrained before ranking; final citations rechecked |
| Agent_runs/jobs | Actor/org/session binding, graph/schema/config versions, status, cancellation; bounded job attempts and DB-time lease with monotonically increasing epoch on reclaim |
| Checkpoints/run_events | Run ownership through FK and scoped service; checkpoint graph/schema version; unique `(run_id, event_seq)`; public sanitized events separate from private execution state |
| Confirmations | Server-issued opaque random handle stored hashed; run/actor/org/action/canonical payload hash, expiry, consumed/result fields; draft change invalidates old approval |
| Tickets/action_results | Unique non-null `confirmation_id` on ticket; unique `(org_id, actor_id, action, idempotency_key)` action result; immutable canonical payload hash; pending `ticket_id` may be null, committed mock-ticket result references exactly one ticket. One resume intent per `confirmation_id` binds the first key and one job; reclaim reuses it |
| Audit/feedback/metric/eval records | Scoped append-only audit; bounded redacted feedback; metric/data/rubric/release lineage; no sealed raw item or unrestricted log bodies |

Relational constraints complement application checks; they do not replace authorization. N07 implements versioned local migrations and real PostgreSQL constraint/concurrency checks in the isolated database lab; application authority, worker lease fencing and end-to-end recovery remain future work. Required expiry/retention durations, resource budget and bounded-work settings must be set before their dependent execution; no indefinite retention or zero-cost assumption. Use synthetic or expressly authorized data only. Raw sources stay private; ingestion validates manifests/schema/time/duplicates before publication and index build. Never fetch arbitrary URLs proposed by a model/document.

## 5. HTTP and failure contracts

All routes are proposals for later OpenAPI/contract tests. The role of each interface is fixed here; concrete schemas and limits are verified during implementation. Errors expose `code`, safe English `message`, `request_id`, optionally authorized `run_id`; no stack traces or unauthorized identifiers.

| Route | Boundary and expected behavior |
| --- | --- |
| Auth login/callback/logout; `GET /api/me` | Login validates state/nonce/PKCE; logout mutates under CSRF protection; missing/expired session returns 401 |
| `GET /api/orders/{id}` / `GET /api/tickets/{id}` | Apply organization and object predicate in query; absent and inaccessible object both return 404 without existence clues |
| `POST /api/agent/runs` | Authenticate, CSRF, validate workflow/input and admission budget; transaction creates run/job/initial event, then returns 202 + `run_id`. Client idempotency key scoped to actor/org/workflow; same payload returns same run, conflicting payload 409 |
| `GET /api/agent/runs/{id}` / `GET /api/agent/runs/{id}/events` | Owner-scoped status and sanitized durable event sequence; bounded reconnect cursor, heartbeat and reauth; never expose raw checkpoint state |
| `POST /api/agent/runs/{id}/confirm` | Bound grant + client idempotency key; validate scope/hash/expiry, lock authority then run then grant/intent, validate allowed run state, and atomically reserve one resume intent/job per confirmation; 202 means queued, not ticket created. Terminal committed duplicate can return its authorized stored result |
| `POST /api/agent/runs/{id}/cancel` | Owner + CSRF; serialize on run row, record cancellation intent; stop future work; already committed outcome remains visible and cannot be erased |
| `GET /api/analytics/service-metrics` | Session + role + org predicate; allowlisted metric/time/dimension, bounded parameterized SQL using read-only role |
| `POST /api/feedback` | Session + CSRF + run ownership; bounded text and deduplication; redacted audit |

For valid identity without an allowed capability use 403; for unauthorized object lookup use 404; validation failure 422, stale/tampered/consumed-conflicting confirmation or idempotency/version conflict 409, expired unconsumed grant 410, admission limit 429, unavailable dependency 503. A failed async step produces a durable failed run with safe error, not an HTTP success claim for business work. Do not fabricate empty success on DB/model timeout.

Run states: `queued → running → waiting_confirmation → queued → running → completed`; valid error paths reach `failed` or `cancelled`. Waiting for a human releases the job lease and consumes no running worker. Finite grants/retention still apply. The run can complete with an answer/metric and no ticket. If a write already committed, final state/outcome must reflect that write even if a later request asks to cancel; no false cancelled-with-no-effect display.

## 6. Confirmed effects and recovery

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as BFF
    participant D as PostgreSQL
    participant W as Worker
    B->>A: Confirm exact draft and idempotency key
    A->>D: Reauthorize and atomically store resume intent
    D-->>A: Commit
    A-->>B: 202 and run_id
    W->>D: Short claim transaction with new lease epoch
    D-->>W: Job claim
    W->>D: Reauthorize and execute atomic ticket transaction
    D-->>W: Ticket plus stored result committed
    W->>D: Persist compatible checkpoint or reconcile result
    B->>A: Read owned run events
    A->>D: Reauthorize and fetch sanitized event batch
    D-->>A: Actual durable outcome
    A-->>B: Committed mock ticket result
```

1. Canonicalize typed action payload server-side with stable encoding; include actor/org/run/action and exact immutable draft reference in the confirmation binding. Never hash a model's unvalidated arbitrary JSON and call it approved. A changed payload needs a new preview and grant. The confirm endpoint schedules execution; it is not a second ticket-writing path. Its short transaction locks current authority rows, then run, then grant/resume intent and idempotency records. Reauthorize and validate state under those locks: only `waiting_confirmation` may create a new resume; cancelled, failed or completed runs cannot be resurrected. Atomically create a unique resume intent keyed by `confirmation_id`, bind its first scoped idempotency key/payload, reserve a pending action result (no ticket yet), create one job and change state to queued. Identical pending retries return the same queued run without another job; a different key for that pending/consumed grant is 409. Job reclaim reuses the same job/intent. An authorized committed duplicate is resolved first and can return the existing result without requeueing a terminal run. A grant may expire while queued, in which case the worker rejects a new effect.
2. Claim a bounded job using a short transaction with row locking and `SKIP LOCKED`; update worker ID, DB-time expiry, attempt count and increasing `lease_epoch`. Claim/renew transactions touch jobs only and commit before business locks. Queue skipping is for work distribution, not a consistent business query or an exactly-once guarantee.
3. No DB transaction remains open during model/network calls. Budget checks reserve finite remaining call/step/token/time allowances atomically at run level before calls; counters survive reclaim and are not reset per worker attempt. Persist step output only while still owning the live epoch; stale workers stop and cannot publish public events, checkpoints or writes. Persisting a checkpoint uses the same fencing boundary (or an adapter in the same transaction); an unfenced stock saver cannot satisfy this design. Validate the concrete integration in N15.
4. For an effect, take a short transaction: lock/revalidate originating session and membership, then run, job, confirmation and action-result rows in a consistent order. Confirm grant actor/org/run/action/payload; reauthorize target object; check cancellation, current worker/epoch and DB lease time. Membership/revocation updates and effect decisions serialize on the same authority rows. Recheck validity immediately before the effect; a serialized committed effect cannot later be retroactively revoked.
5. Under those locks, first look for a matching committed idempotent result. Same key/payload and still-authorized actor returns that result without needing to consume an already-consumed/now-expired grant again. Same key/different payload is 409. Otherwise require a valid unconsumed grant and write ticket + consume grant + action result + audit + run business outcome/durable event atomically. Unique confirmation ID prevents another key creating a second ticket from the same grant; return a conflict rather than treating a second key as a new approval. Grant expiry applies to new effects; it does not delete a valid committed outcome.
6. Crash before commit rolls back the whole effect. Crash after commit but before graph checkpoint/response is recovered from the stored action result and run outcome; no duplicate effect. Reclaim checks authorization, version and budgets; incompatible graph/schema produces `VERSION_CONFLICT` and controlled failure/repair, never a blind replay. N15/N16 must prove fencing, compatible saver and effect reconciliation under concurrent failure.
7. Cancellation also locks the run before relevant job updates. If cancellation commits first, no later effect may commit. If effect commits first, report the existing ticket honestly; cancellation only prevents remaining work. Model calls may already have incurred cost and cannot always be stopped remotely. Retry attempts are bounded; provider retry never directly authorizes another ticket.

These are project design choices requiring implementation tests, not a claim of distributed exactly-once execution. PostgreSQL row locks/constraints and LangGraph checkpoints are mechanisms; the application must implement the above domain invariant. References: [PostgreSQL locking](https://www.postgresql.org/docs/18/sql-select.html#SQL-FOR-UPDATE-SHARE), [constraints](https://www.postgresql.org/docs/18/ddl-constraints.html), [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence). Docs inspected 2026-10-06; deployment version selection remains N03/N04.

## 7. Bounded failures, privacy and verification plan

| Failure/boundary | Designed outcome / later proof |
| --- | --- |
| Expired session/revoked permission | 401/403 or safe async terminal error; no further protected step or event; test logout/revoke during queued work and stream in N08/N09/N15 |
| Database unavailable | Fail closed; no 202 without durable commit; bounded connection/statement timeout; transaction outcome reconciled by idempotency, N15/N16 |
| Model timeout/invalid output | Bounded deadline/retries; validate and fail explicitly, retain usage/error metadata; fake model only in explicitly labelled local/CI mode, N14/N15/N26 |
| Stale lease/process crash | Reject stale persistence/effect; finite reclaim; committed result reconciliation; N15/N16/N24 |
| Prompt injection / unauthorized retrieval | No privilege change; ACL prefilter both search paths and final citation recheck; N12–N16/N25 |
| Logging/model/trace disclosure | Allowlisted metadata only: request/run IDs, versions, timings, counts, safe error class; redact before emission; N19/N23/N24/N25 |
| Cost or resource pressure | Validated finite step/tool/token/context/time/retry/concurrency/query/retention settings; fail readiness or reject execution if required limits absent; owner monetary ceilings before paid calls, N04/N15/N26 |
| Release/restore mismatch | Compatible graph/schema/image and isolated restore tests; application rollback does not roll back data, N27/N28 |

Existing targets stay unmeasured: API p95 ≤1 s at 20 concurrency/at least 200 requests; complete Agent p95 ≤20 s at 5 concurrency/at least 60 tasks; rollback ≤15 min; isolated restore ≤60 min; proposed RPO ≤24 h. Record failures/timeouts and workload versions; HTTP 202 latency is not end-to-end completion. Node design does not prove these targets or set unknown costs/retention to zero.

Session/log guidance reference: [OWASP session management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html). Provider settings, grant TTLs and proxy settings are implementation inputs to verify; this design does not certify compliance or vendor support.

Design verification follows [W01–W04 and threats](threat-model.md). All seven N02 ACs and ten selected SQE controls are traced in N02 traceability (owner-local material). The owner reviews the Chinese card; generated inspection, automated kit checks and supplementary agent review are not human walkthrough or runtime tests. Detailed alternatives and revisit conditions are in [ADR-0001](adr/0001-modular-monolith.md), [ADR-0002](adr/0002-durable-jobs-and-confirmed-effects.md) and [ADR-0003](adr/0003-identity-data-and-cloud-boundaries.md).

## 8. Prospective AI integration amendment, 2026-10-13

[ADR-0004](adr/0004-ai-integration-boundaries.md) specifies the authorized bounded LangChain answer adapter, local read-only MCP tool adapter, context/memory, caching and telemetry boundaries. Authorization stays in existing services; LangGraph remains the sole main orchestrator. The fixed N06 fake response is preserved. An authenticated, versioned live response requires coordinated server/client changes and bounded network execution; reusing a service boundary is not wire compatibility. This design amendment changes no startup code, frozen data, migration entity, deployed service or prior result. Future packages/provider support remain unverified until their scoped proof.

## Current N08 identity increment

The same modular monolith now supports optional Cognito authorization-code login, a server-only PKCE verifier and single-use browser-bound callbacks. ID tokens are verified and discarded; no refresh token is retained. PostgreSQL stores opaque session hashes and CSRF hashes and rechecks one current active membership. Exact HTTPS origin, host-only secure cookies, CSRF plus Origin on logout, short database timeouts and query-redacted access logs bound the local service. No request can choose an organization or provision an account. `/api/me` exposes the current session; the N09 addition below guards business reads. Real Cognito smoke and public-ingress rate/body/forwarded-header controls remain required evidence, not implemented deployment claims.

## Current N09 authorization increment

[Business authorization](access-control.md) implements role and ownership predicates for authenticated orders, policy metadata, committed tickets, runs and sanitized event metadata. API and internal passive tool/checkpoint reads reuse one service. Session, user and current membership locks remain held through scoped SQL reads; expiry is rechecked using database time before return. Administrator capability never removes organization, ownership or explicit policy-ACL restrictions.

Current run metadata may be read by a new valid session of its owner, subject to the current workflow capability. Events, private checkpoints and support-tool reads require the exact originating session; none of these passive reads permits execution or resume. Policies are filtered in SQL before the candidate limit, and support selection derives region from an owned order. Actual retrieval, model submission, durable workers, checkpoint compatibility/fencing and confirmed writes still require their scheduled controls and integration proof. These implementation additions preserve the earlier frozen design/candidates and do not establish acceptance or live Cognito evidence.


## Local policy retrieval increment

The retrieval module now adds versioned paragraph ingestion, 256-dimensional untrained lexical vectors in pgvector and exact cosine ranking of a materialized authorized candidate set. It reuses the current-session transaction and authoritative policy ACL/region/effective-period predicates, locks metadata/chunks and checks source hashes before returning text. No generation, external embedding service or orchestration framework is added. The HNSW index exists but the correctness baseline uses exact ranking; no approximate-index speed benefit is claimed. The disposable image now includes pgvector 0.8.7 on PostgreSQL 18.6. [Retrieval contracts and local reproduction](retrieval.md) describe the implemented scope.


## Local semantic comparison increment

N13 adds a bounded local trained MiniLM encoder and an internal four-arm retrieval
comparison. The existing HTTP/workbench remains explicitly lexical-only; later
answer integration needs its own versioned contract. No second service,
orchestrator, generated answer or external telemetry is added.

An initial short authorization transaction rejects invalid access before model
work. Encoding then occurs without database locks. A new transaction rechecks
identity/object scope and obtains one eligible candidate snapshot for all arms;
BM25 statistics cannot see other organizations. Current policy time is controlled
by the server, with trusted historical time restricted to offline rehearsal.
Semantic 384-dimensional storage is separate from the frozen lexical 256-dimensional
index. Compatible model/source/configuration hashes and current authority are
required before return. See [retrieval](retrieval.md) for bounds and evidence limits.

## N14 answer boundary

The authenticated answer service adds direct verified policy selection, a deterministic delivery finding and a template. Optional LangChain content planning runs in an isolated bounded process outside database transactions; returned plans can only arrange server-owned clauses. A final authority and evidence snapshot check precedes release of any result. A separate versioned browser contract preserves the old lexical evidence and fake-demo paths. No durable run, business write or live model activation is introduced. See [implemented answer contract](answers.md).

## N15 bounded local execution

The durable order-support mechanism now implements the designed PostgreSQL claim/epoch and authority boundaries, actual one-node LangGraph transitions, application-owned fenced checkpoints and separate worker entrypoint. API202 admission, cancellation and safe event replay are present. The selected journey stops at `waiting_confirmation` without a grant or effect; service-analysis domain execution and confirmed tickets remain later units. Refer to [runtime and recovery contracts](agent-workflows.md) for precise budgets, checkpoint semantics, local image proof and remaining deployment/human gates. Earlier N09/N14 source candidates and accepted observations remain preserved.


## N16 local confirmed-action increment

[Confirmed simulated tickets](mock-tickets.md) now implements the selected order-support effect protocol. An immutable stored draft binds exact order/category/summary, originating authority, current deterministic evidence and a finite grant. Confirmation admission creates one intent/result/job; the worker atomically commits ticket, grant consumption, audit, result, event/checkpoint and terminal states. Matching committed retries return the saved result. Fresh authority, bounded corpus locks (including newly inserted policies), policy temporal-boundary guards and lease fencing protect the final decision. These short local locks can contend with policy maintenance; production throughput is not inferred. No external customer effect is integrated.

The separate [local read-only MCP adapter](mcp-tools.md) uses trusted host identity and existing object authorization. It has one lookup tool, isolated stdio transport, bounded cancellable query processes and production-disabled startup. It neither approves a draft nor writes tickets. Workbench confirmation and saved-outcome recovery reuse the existing backend and independent worker; no second orchestrator, backend or database is introduced. Earlier N15 read-only runs still stop awaiting explicit approval.


## N17 current aggregate-analysis increment

N17 (development unit 17) adds the separate `/analytics` page and authenticated `GET /api/analytics/service-metrics` within the existing modular monolith. The current authority transaction coordinates with a separate restricted PostgreSQL LOGIN that can execute one fixed aggregate function and has no raw-table grants. This implements the scoped read-only analysis slice described earlier; it introduces no second backend, orchestrator, evaluation framework or model call. The worker and confirmed-action path stay separate.

The service role aggregates its own orders; analyst/admin roles aggregate their current organization. Role expansion for analytics does not grant analyst order-detail or write access. The shared fixed cutoff is paired with current scoped database records and their fingerprint, not reconstructed historical events. Percentage-point differences use original count fractions before final rounding. Source passages are permission-checked methodology guidance; unsupported causal explanations remain an explicit evidence gap. See the [analytics contract and local walkthrough](analytics.md).

### N19 bounded security additions

A shared fixed-classification audit helper emits sanitized rejection metadata without request/model content. The local MCP host drains stderr through a bounded canonical-record filter; its stdout protocol and authorization remain unchanged. These diagnostics are not durable or authenticated audit storage, and no external exporter is enabled. The optional answer generator atomically reserves trusted conservative estimated-dollar and call allowances per instance before launch, retaining failed-call reservations. It remains disabled by default and is not a persistent account billing cap. See [security regression contract](security-regressions.md) for exact limits and the local-versus-deployed evidence boundary. No dependency, migration, cloud route or business permission is added.
