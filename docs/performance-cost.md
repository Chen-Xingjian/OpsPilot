# Performance, resilience and cost

This is a bounded local development measurement, not an AWS capacity certification or live-model benchmark. Existing one-second read API and twenty-second Agent p95 design targets remain unchanged. A passing local observation cannot pass the real deployment, billing, identity or human-review gates.

## Workload and timing

Run from the repository root, with Docker Desktop running and the locked project environment installed:

```bash
bash scripts/performance-lab.sh --output qa/n26-performance-first
```

Use a new output directory for each explicitly declared attempt. Existing results must not be overwritten or silently replaced with a better run. Preparation and warm-up are recorded separately from measured samples. The runner owns its disposable PostgreSQL database and loopback service/worker processes; it must not accept a shared database or arbitrary HTTP target. It does not modify an already running owner workbench.

| Workload | Declared measured samples | Concurrency | Timing boundary |
| --- | --- | --- | --- |
| Authorized read-only order API | 200 | 20 client lanes | Request start to response or observed failure |
| Durable Agent investigation | 60 | 5 client lanes | Initial submission to observed terminal state, including polling and queueing |

The client concurrency is a maximum number of outstanding operations, not a promise that every instant contains that many server requests. Agent submission returning HTTP 202 means accepted for processing; it is not a completed task. A waiting-for-confirmation state cannot be reported as completed success. The workload uses explicit local server sessions, permitted synthetic orders and deterministic rules and the existing LangGraph workflow, without generation. No paid provider or external exporter is enabled.

Record warm-up counts, request/run correlation, exact fixtures/source/locks, Python/platform/PostgreSQL/image versions, model mode, worker count, database/network profile, timeouts and the workload start/end. Retain per-sample outcomes and first failures. Connection errors, HTTP 429 rate/admission refusals, timeouts, cancellations and incorrect business results remain in the declared denominator. The runner is not a full production TLS/identity/network/availability replica.

## Percentiles and failure denominators

For n recorded durations sorted ascending, nearest-rank p95 is observation `ceil(0.95 * n)`. Report the number of recorded samples and the fixed declared denominator; a missing sample does not silently shrink the workload. Separate all observed durations from success-only durations. Neither percentile can hide failure counts or stand in for a success rate. Timed-out/cancelled observations are censored: their observed waiting time is not the unknown time at which a successful operation would have completed.

A latency target passes only for the explicitly measured local scope and complete workload; it is not a release gate pass. Report unexpected failures and missing samples separately even if fast errors produce an apparently low percentile. Warm-up results stay visible outside the measured denominator. Small synthetic samples and one local machine cannot establish a general production distribution or user time savings.

## Fault and budget boundaries

Use existing deterministic limits and redacted observations for admission refusal, run deadline, step/context exhaustion, cancellation, model timeout/degraded template behavior and estimated pre-dispatch budget reservation. Fault injections are labelled rehearsals. The measured load uses real loopback HTTPS; focused fault requests use in-process transport. Durable step/context/deadline exhaustion is injected into the owned database rather than waiting for the normal deadline. The separate model-timeout double expires a real 25 ms local timer without calling a provider. A local alert receipt demonstrates local handling only; it does not demonstrate email, CloudWatch or account-budget notification delivery. No estimate or alert is a hard billing cap.

The Agent's context-unit bound is its existing conservative character-based budget, not exact provider token usage. Token usage, reserved usage and billed usage are different quantities. Actual provider timeout/429 behavior and live budget alert delivery need an authorized real environment; local doubles cannot establish them.

## Cost accounting

Model cost per successful task uses the cost of **every model attempt**, including failed attempts and retries, divided by successful tasks from the same workload/configuration/window. Do not count retry attempts as extra successful tasks. If there are no successes, the quotient is unavailable. Missing usage or unmatched billing remains unknown, not zero. Actual invoice charges must be reconciled with their period and scope; helper validation cannot authenticate supplied bills.

Dated input/output token rates can produce an explicitly labelled estimate when usage is complete. Decimal arithmetic, finite nonnegative inputs, unique attempt IDs and fixed task identities prevent accidental duplicate or invalid totals. Caller-provided rates are not verified current prices. No live prices are selected or claimed by the local lab.

Keep model charges separate from the entire demonstration environment: compute/Kubernetes/control services, managed database, load balancer, network transfer, storage, telemetry, retained backups, taxes and any other actual charged services. Missing inventory, billing window, approved ceiling or rates keeps totals and target compliance unavailable. Zero provider calls in the local template run does not establish a zero cloud bill.

## Policy retrieval cache decision

No application result cache is introduced. The isolated comparison repeats one authorized, version-bound development retrieval with identical scope/query/effective time. First use versus immediate repeat is not proof that operating-system, database or storage caches were cold; preparation may already warm them. One pair is diagnostic, not statistical evidence for universal speedup.

Authorization and current policy eligibility are rechecked on every query. A cache would add revocation/version-invalidation risk with no demonstrated need from this bounded evidence. Any future result cache requires bounded lifetime/size and a key including authorization scope, policy/index version and normalized query, with explicit revocation/version tests. Never cache confirmations or reuse generated user answers across users. A database or operating-system page cache is not an application authorization-result cache.

## Reproduction and limits

The regular `bash scripts/check.sh` command includes performance-helper correctness checks; this is separate from the explicit measured workload. Keep raw output directories private and publication limited to implementation and technical documentation. Inspect the actual report before making claims; output creation alone is not a passing workload. A change affecting runtime, configuration, data or workload requires a new declared version-bound run. Pure documentation or test-discovery edits may reuse unchanged runtime measurements only with an exact diff and explicit impact assessment; preserve the original source freeze and raw results.

The pending real-environment work includes authorized model access, target/account and approved budget, live latency/error measurements, complete billing reconciliation, real budget alert delivery and genuine non-author review. Retain existing dependency/image/infrastructure findings and owner decisions. No deployment or next delivery node follows from running this local command.
