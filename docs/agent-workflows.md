# Durable local workflows

N15 implements a bounded order-support journey using the existing PostgreSQL tables, an additive `agent_runtime` table, a real LangGraph graph and a separate worker process. It adds no Redis, Celery, second backend or paid model invocation. The service-analysis domain workflow and confirmed ticket effects remain later work. The workbench's existing explanation button stays synchronous; there is no new durable-job UI in this increment.

## Admission and observations

Authenticated same-origin clients can submit a bodyless `POST /api/agent/runs?order_id=...&q=...&request_key=...` with the secure session cookie and exactly one valid `X-CSRF-Token`. Only the three named query parameters are accepted. The server binds user, organization, originating session, supported workflow and immutable input hash. A request key is 1–128 URL-safe identifier characters; a question is nonempty and at most2000 characters. Identity, historical time, limits, provider and workflow are not caller-selected parameters. Admission checks current order access and limits each owner to four active runs.

HTTP202 means the durable run/job was queued, not that a business effect succeeded. A repeated key with identical input from the same original session returns the existing run. Different input or another login cannot rebind it and receives409. Mutations require origin and stored session-CSRF verification. Existing protected body rejection remains enabled.

`GET /api/agent/runs/{id}` returns the existing minimal owner-scoped metadata. A new valid session of that owner may read this metadata, subject to current workflow capability. `GET /api/agent/runs/{id}/events?after=0` requires the exact originating session and returns only sequence, a fixed safe event kind and time. Route/retrieve/tool names are visible; arbitrary payloads, raw questions, tokens, order data, checkpoint state and private reasoning are not. Unknown internal kinds retain the existing generic projection. Events are ordered, capped at100 per page and can be replayed using the last sequence as cursor.

`POST /api/agent/runs/{id}/cancel` is bodyless with the same origin/CSRF protections and no query parameters. It applies only to the originating session's N15 runtime. It serializes with worker publication, persists cancellation and prevents later work; terminal runs are not resurrected. The confirm endpoint, executable grants and ticket commit are not implemented here.

## Graph, runtime skills and memory

The fixed path is `route → retrieve → tool → confirmation` when the N14 deterministic finding permits a proposed delay follow-up. Otherwise it proceeds to `completed` with an informational or explicit evidence-gap finding. Authority, changed material context, incompatible state or exhausted budgets yield `failed`; an authorized cancellation yields `cancelled`. At `confirmation` the run enters `waiting_confirmation` and releases its worker. This is a stop boundary, with zero confirmation credentials and zero tickets.

The actual LangGraph graph executes one node to `END` per call. The worker reads a versioned checkpoint cursor, invokes that graph and atomically persists the resulting transition under the live lease fence. This is application-owned node-boundary persistence, not a stock LangGraph saver, internal task replay, an in-memory queue or FastAPI background task. Interrupted read-only computation can repeat; a completed persisted node is resumed from its next cursor. No exactly-once external-action guarantee follows.

Runtime skill contracts are immutable application specifications for inputs, allowed read tools, output schemas and stop conditions. They differ from the Codex project coaching skill. Questions and retrieved policy text cannot register a tool, change a skill or grant authority. Inherited framework callbacks and tracing are explicitly isolated and disabled. No model or external telemetry runs.

Temporary context stores only the versioned finding, rule/citation identity and source fingerprint. Current authorized facts and passages are read again at relevant boundaries. A 60-second context lifetime cannot be refreshed merely by recovery; changed order, policy, source, role or finding invalidates stale work. Terminal/waiting transitions clear reusable context. Historical checkpoints retain safe version/finding/fingerprint audit metadata. There is no conversation memory or cross-run/session context reuse. The bounded original request remains private execution input; no claim of a production retention policy is made.

## Durable limits and ownership

| Bound | Current value and meaning |
| --- | --- |
| Reserved graph steps | At most8, including interrupted reservations; recovery does not reset them |
| Execution attempts | At most3; a later claim only finalizes exhaustion and cannot execute a fourth graph attempt |
| Run execution deadline | 120 seconds using PostgreSQL time, checked again after final snapshot waits |
| Lease | 10 seconds, renewable only by its live worker/epoch |
| Temporary context | 60 seconds, with explicit version and stale-state rejection |
| Selected context size | At most8192 UTF-8-byte upper-bound units per context and32768 cumulatively; these are conservative local accounting units, not measured model tokens |
| Model output/use | Zero tokens/calls in N15; no configured model is invoked |

Claims use short transactions and `FOR UPDATE ... SKIP LOCKED`, touching only job locks before commit. Reclaim increases the lease epoch. Protected execution/persistence locks originating authority, run, job and runtime state consistently. Current database time fences publication again at the final boundary. A stale worker cannot publish an event, checkpoint or terminal result after lease loss. Deadline, context expiry, step and token reservations persist in PostgreSQL across API/worker restarts. Exhausted jobs become durably failed rather than disappearing from the claim query.

Current session resolution by stored session ID preserves the existing live-session, user, full-membership and sole-active-organization checks. No bearer token is stored for recovery. A new login cannot resume the old run. Database transactions end before graph computation; the final transaction rechecks authority and material source context before publishing. Lost fences or database failures are never converted into a success claim.

Schema revision `0007_durable_agent` adds runtime storage/indexes without rewriting the six earlier migrations. Only jobs joined to the new runtime are claimed; historical fixture jobs are not executed. The worker currently accepts the existing explicitly owned loopback database target, not arbitrary deployment destinations.

## Reproduce process death and recovery

From the local project root, with Docker Desktop running:

```bash
cd "$(git rev-parse --show-toplevel)"
bash scripts/agent-lab.sh --output qa/n15-owner-recovery.json
```

Existing output files are refused; choose a new filename for a new disclosed run. The lab creates its own database, uses synthetic local sessions and the real in-process ASGI application, starts a separate Python worker, pauses after a committed checkpoint, kills it with SIGKILL, waits for the real database lease to expire, and starts a fresh worker. No clock override is used. It also checks a competing claim, stale worker publication, scoped status/events, a new owner's session, queued cancellation, and revocation before queued execution. Dedicated database tests additionally cover authority/material changes during execution and final time-boundary races.

Expect six numbered success observations, `N15 scenario checks passed; confirming cleanup.`, then `Owned disposable database removed.`. The JSON file preserves passed, failed and unattempted observations if a later step fails, and records cleanup separately as true, false or unknown. This CLI test does not establish browser interaction, live Cognito, cloud deployment or human acceptance. It creates no approval, ticket, refund or customer communication. Existing workbenches/containers are left alone.

## One backend image, separate processes

The project-root build context is explicitly restricted by `.dockerignore`. It excludes owner reports, credentials and local environments. Base Python and uv images are pinned by digest; dependency installation uses the locked Python project. The runtime uses a non-root numeric user. See [Docker's build guidance](https://docs.docker.com/build/building/best-practices/) for pinned bases and restricted contexts.

```bash
docker build -f backend/Dockerfile -t opspilot-n15-local:dev .
# API process: the image's default command runs Uvicorn.
docker run --rm --network none --read-only --tmpfs /tmp opspilot-n15-local:dev
# Separate worker entrypoint in the exact same image:
docker run --rm --network none --read-only --tmpfs /tmp opspilot-n15-local:dev python -m app.worker --help
```

The API default command exposes process health but needs explicit valid authentication/database configuration for protected work. Worker execution requires `OPSPILOT_DATABASE_URL` and the owned-loopback target guard. Do not supply credentials in command-line arguments or image build arguments. The image smoke proof runs its API and worker CLI as user10001 with no network and a read-only root; it does not prove a deployed container-to-database topology. The local build targets arm64; amd64/cloud readiness and OS-image advisory scanning remain separate unverified work.

For a configured owned local database, the same source environment can run `python -m app.worker --once --worker-id worker-1`. Without `--once`, the worker polls until interrupted. The API and worker share one module/image set but run as separate processes. No service is silently started by importing the queue API.

Run `bash scripts/check.sh` for the existing complete project checks. New database checks cover real process death, migrations, single claim/skip-locked competition, old epochs, durable budgets, authority/context drift and cancellation. Owner acceptance, genuine non-author review, real model comparison and future confirmed-effect proof remain separate.


## N16 explicit effect resume

The N15 unconfirmed journey remains read-only and stops at `waiting_confirmation`. N16 adds an explicitly approved, immutable [simulated-ticket draft and atomic effect](mock-tickets.md) through the same durable worker. It creates a separate confirmation-linked job without resetting prior run counters. The effect window is bounded by both grant expiry and 120 seconds after admission; fresh authority and policy context are checked again. One atomic database result is the business truth. The default workbench lab remains API-only; add `--worker` for the complete local confirmed-action journey. The existing N15 interruption rehearsal still creates no ticket or grant.
