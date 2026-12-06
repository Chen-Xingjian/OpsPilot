# ADR-0001: A modular monolith with bounded workflows

- Status: `proposed_for_N02_owner_acceptance`
- Date: 2026-10-06
- Foundation: the accepted N01 scope; this ADR refines its architecture without adding a business workflow.
- Decision owner: project owner. Design and implementation executor: Codex. Implementation technical reviewer: a genuine non-author human, still to be appointed before the applicable gate.
- Related: [architecture](../architecture.md), [threat model](../threat-model.md), [repository layout](../REPOSITORY_LAYOUT.md), Chinese reading version (owner-local material).

## Purpose and decision

Deliver the order/policy/mock-ticket and service-metrics/SOP workflows within the six-week capacity. Use one Python/FastAPI modular application and one React/TypeScript UI. Build the API and worker from the same backend image, with distinct entrypoints and separately bounded concurrency. Their shared code and database contracts do not require a network service between every module.

Use PostgreSQL for business data, server sessions, durable jobs, events and checkpoints, with pgvector for the planned vector retrieval path. Begin with a measurable retrieval baseline; add scoped BM25 plus vector retrieval and RRF under the existing retrieval nodes. Use a model adapter and deterministic test model; the latter never silently substitutes for the real-model acceptance route.

Use LangGraph for an explicitly bounded state graph. Step, tool-call, token, elapsed-time and retry budgets are server controlled. Model output proposes content or a tool intent; deterministic application code owns authorization, confirmation and writes. [ADR-0002](0002-durable-jobs-and-confirmed-effects.md) owns durable execution and local side effects; [ADR-0003](0003-identity-data-and-cloud-boundaries.md) owns identity and cloud boundaries.

Keep `backend/app` module interfaces and `frontend/src/features` aligned with the canonical layout. The API owns request/schema handling, auth/authz owns identity and scope, business modules own rules, retrieval owns eligible evidence, agent owns orchestration, worker owns claims and recovery, and the shared database layer owns transaction plumbing. No module receives raw user-selected SQL or model-selected unrestricted credentials.

## Alternatives and tradeoffs

| Alternative | Benefit | Reason not selected now; revisit trigger |
|---|---|---|
| Java as a second backend | Can demonstrate a specifically required JVM capability | Adds a runtime, duplicated contracts and deployment/debugging work without a current business need. Revisit only for an agreed job-target requirement with a bounded module and an equal capacity tradeoff. |
| Microservices | Independent deployment and team ownership | Adds network failures, cross-service authorization and distributed transaction work to a single-owner project. Revisit when measured scaling or separate team ownership makes one module's independent lifecycle necessary. |
| Nacos | Dedicated service/configuration management | Kubernetes Service DNS and versioned configuration already cover the planned discovery/configuration needs. It is not the frontend observability component. Revisit for a concrete configuration/discovery requirement that the selected platform cannot meet. |
| Multi-cloud | Alternative provider route and resilience options | Duplicates identity, IaC, operations, cost proof and acceptance paths. Revisit only for an explicit availability, residency or provider constraint and an approved capacity change. |
| Additional agent frameworks or unconstrained multi-agent execution | Additional orchestration capabilities | Overlaps the bounded graph and makes state, retries, permissions and evaluation harder to attribute. Revisit only after a measured use case cannot be expressed clearly in the selected graph. |
| Redis/Celery or another broker in the first release | A dedicated queue/worker ecosystem | Introduces another stateful service before PostgreSQL job limits are measured. Revisit after contention, queue volume or routing requirements exceed the tested durable-job design. |

## Consequences, pending proof and revisit

The application is simpler to build and debug, but shares database capacity and coordinated schema releases. API and worker limits must prevent long jobs from exhausting request or connection budgets. Module boundaries and migration compatibility need real implementation review; “monolith” is not an exemption from authorization or isolation.

N02 supplies a design, not a running system. N03 and later implement and verify the layout, imports, image/entrypoint contracts, interfaces and workflows. N04 proves supported versions and the selected deployment/model route. Concurrency, retrieval quality, end-to-end latency and operational cost remain unmeasured. Revisit this ADR using an actual failing budget, operational constraint or approved requirement, recording replacement cost and affected acceptance criteria before changing the baseline.
