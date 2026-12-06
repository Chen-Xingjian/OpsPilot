# ADR-0004: Bounded AI integration without replacing startup contracts

Date: 2026-10-13. Status: implementation guidance within the authorized prospective job-coverage refinement; this is not a runtime result or a new owner-acceptance record. Earlier accepted/candidate artifacts remain historical snapshots. Owner reading version: synchronized Chinese/English ADR (owner-local material).

## Context and decision

Keep the Python/FastAPI modular monolith, React/TypeScript, PostgreSQL/pgvector and AWS route. LangGraph remains the sole main workflow orchestrator. The limited exception to ADR-0001's additional-framework exclusion is LangChain inside the answer service and one local read-only Model Context Protocol (MCP) adapter around an existing authorized tool. Neither introduces another backend, deployment, database or autonomous agent loop.

The current startup demo is intentionally narrower than the planned application. `backend/app/answers/fake.py` uses a synchronous adapter and exact deterministic text validation. `backend/app/orders/contracts.py` permits only `model="fake"`, development identity and one fixed synthetic evidence item. `frontend/src/api/orders.ts` validates that same envelope and uses `credentials: 'omit'`. These constraints protect the demo; they are not defects to weaken for a framework demonstration.

## Answer boundary and migration

- Place the bounded LangChain model/prompt/structured-output integration within `backend/app/answers`. Reuse the domain service boundary, not the fixed demo wire schema or exact-text validator. Preserve the fake adapter and its regression route/fixtures.
- During N08–N11 identity/UI work, define an explicit authenticated API contract and coordinate server schemas, browser parser/types, same-origin session-cookie handling and login/revocation/error states. Never infer production authority from the demo's actor or accept a browser/model organization field. Keep the demo disabled outside development. Test that live responses cannot be mislabelled as fake and that a fake/local session never unlocks real data.
- During N14, version the live answer/evidence contract for order facts and applicable policy passages, model/prompt identity, provenance, uncertainty and safe failures. Validate citations against the current authorized evidence set and conclusion support. Structural parsing alone does not prove truth. No model output asserts a committed action.
- The existing synchronous adapter is suitable only for the bounded deterministic demo. Network-backed generation needs bounded asynchronous I/O or explicit isolation, deadlines, cancellation and capped retries. Durable work belongs to the planned worker/jobs boundary; a disconnected browser does not prove job cancellation or completed effects. Never hold a database transaction during a provider call.
- Run template and live-model comparisons on identical permitted development evidence, with fixed versions, attempts, rubric, latency and all-attempt cost. Keep first failures and absent/conflicting/expired cases. A fake result cannot populate the live-model comparison row. Preserve evaluation isolation and hard security gates.

## Tool, context and telemetry boundaries

The N16 MCP experiment is one local, read-only adapter under `backend/app/tools/mcp`, using standard input/output (stdio) transport and a pinned, documented protocol/SDK version. It calls an existing domain tool; it does not duplicate authorization or expose arbitrary SQL, shell, filesystem access, outbound targets or writes. The trusted host binds an authenticated execution context out of band; model-supplied arguments cannot select actor, organization, session or privilege. Local transport is not authorization. Test actual discovery/calls, unknown tool, malformed input, timeout and same-/cross-organization denial, including fabricated identity fields. Production activation stays disabled.

N15 owns bounded context/token selection, versioned reusable skill contracts, ephemeral run state versus conversation memory versus authoritative facts, and session/membership revalidation on resume. Expire stale context, deny revoked access and cross-session reuse; checkpoints or cached answers cannot preserve obsolete privileges. Record decision outcomes, not private chain-of-thought. N26 assesses whether a bounded cache is useful; preserve authorization, scope/policy/index versions, revocation/invalidation and no confirmation reuse. A justified no-cache choice is valid.

N23 defines redacted model/retrieval/tool spans (timed execution records) and version/latency/error/usage fields. Explicitly disable automatic external tracing/callback export by default, including framework defaults; test that default runs and denied requests emit no raw content or external telemetry. Export only after destination, authority, data minimization and retention are reviewed. Telemetry failure must not break business correctness. LangSmith/Langfuse comparison is separate practice with synthetic data, not implicit deployment authority.

## Compatibility and responsibility

N03's existing lockfiles and checks stay intact until the relevant future integration is implemented. N14 and N16 must resolve and pin packages against the actual Python/Pydantic/runtime versions, inspect transitive dependencies/licensing and run dependency/security checks plus affected regressions. Do not claim compatibility from this design alone. N04's eventual live proof must record exact provider/model/profile, routing, SDK/framework versions, schema/tool behavior and usage/cost; native structured output and client-side parsing are different mechanisms and require explicit evidence. No package, model, region, budget or telemetry destination is selected here.

N05 fixture provenance, access scope, effective versions and hashes remain the reusable foundation. Do not add labels, memories, cached answers or training results to frozen fixtures. Place future question/annotation sets in permitted development evaluation artifacts, grouped by origin; sealed items stay outside ordinary access. Separate training practice requires its own permitted data/split and environment, not extra production dependencies.

N07 can continue its already authorized local database scope: preserve object ownership, policy/source/version relations and synthetic historical ticket semantics. These amendments do not require a new business entity or rewrite its frozen upstream inputs. N01–N06 original acceptance/review gaps remain unchanged. Implementation evidence and human technical review are due when each affected component is built.

## Rejected shortcuts

Do not relax the fake response to accept arbitrary model text, mount an MCP endpoint publicly, trust protocol fields as authority, add an orchestrator, turn on raw tracing, cache confirmations, or edit prior results to advertise coverage. The consequence is coordinated future implementation and measured extra effort, not immediate startup-code churn or a claim of zero schedule impact.
