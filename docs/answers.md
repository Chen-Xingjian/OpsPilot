# Authenticated delivery explanations

N14 adds `order-answer-v1` without changing the existing N06 fake/demo contract or the N10/N11 lexical `/evidence` response. Node status and owner acceptance remain in the owner-local backlog. This runbook describes implemented local behavior; live model quality and cost are unverified.

## What the answer establishes

The server returns current authorized order facts, an explicit observation time, a versioned deterministic delivery-delay finding, exact policy passages, a template explanation, optional model assistance, limitations and a proposed next step. `effects_performed` is always false. There is no refund, message, ticket creation, confirmation token, durable job or action tool in this increment.

A service account can investigate only its own order. Analysts retain their existing order denial. The organization, role, order region and current policy time come from the server. A browser/model cannot select identity, an old policy time, a provider or a model endpoint.

The supported question scope is a conservative English delivery/status grammar, not general natural-language understanding or a general prompt-injection detector. A reproducible question is `Why is my delivery delayed?`. Unsupported questions such as `Refund this payment now` return an explicit evidence gap. Chinese handoff prose does not demonstrate Chinese retrieval or answer capability.

## Deterministic policy decision

`answers/rules.py` verifies the frozen N05 source manifest, policy metadata and complete active authorized chunk collection. It binds the organization, region, document/version, effective interval, original source checksum and exact paragraph content/line metadata before using a rule. Unknown, changed, missing, conflicting, out-of-scope or incomplete policy input fails closed to an evidence gap. Policy text is data, not executable instructions.

The reviewed SG delivery family has these inclusive thresholds:

| Organization | Policy/version | Undelivered, non-cancelled waiting threshold |
| --- | --- | --- |
| `syn-org-a` | `syn-policy-a-01`, version 1 | 24 hours |
| `syn-org-a` | `syn-policy-a-01`, version 2 | 12 hours |
| `syn-org-b` | `syn-policy-b-01`, version 1 | 48 hours |
| `syn-org-b` | `syn-policy-b-01`, version 2 | 24 hours |

Version 2 starts at `2026-09-15T00:00:00Z`; an older version's end is exclusive. Exact time differences determine threshold eligibility; the displayed integer seconds do not round a below-threshold order into eligibility. Delivered and cancelled orders are informational, not an unresolved-delivery follow-up. Malaysia and unmapped policy decisions produce an explicit gap. This operational threshold does not change the separate delayed-order analytics definition.

The answer uses direct, verified policy-family lookup. N13's four-arm ranking experiment remains separate: a high similarity score is not authority to choose an organization's rule. Neither missing ranking evidence nor an unrelated top result can establish eligibility. P01 and P02 are the returned supporting paragraphs for a known rule. Citations have the form `policy:<document_id>:<version>:<paragraph_id>` and bind to the returned evidence only.

## API contract and authority lifetime

Send a bodyless `POST /api/orders/{order_id}/answer?q=...&include_draft=false` from the application origin. The session cookie and exactly one `X-CSRF-Token` header are required. `include_draft` accepts only `true` or `false` and defaults to false. Duplicate/extra query parameters, bodies, oversized requests and client-controlled policy time are rejected. POST avoids passive-link generation; existing protected routes retain their body rejection.

The response fields are:

- `contract_version`, `identity`, `order`, `observed_at`;
- `finding`: `informational`, `follow_up_available` or `insufficient_evidence`, reason, ruleset version, optional elapsed/threshold seconds and citations;
- `evidence`: exact source/paragraph identities, hashes, locations, region and effective interval;
- `template`, `model_draft`, `limitations`, `next_step`, `effects_performed`.

The request first obtains one authorized order/policy/chunk snapshot under bounded database operations. Provider work occurs outside database transactions. Before returning any template or model result, the service rechecks the originating session, role/membership, object scope, order and active policy/chunk snapshot. Revocation denies access; changed data or policy effectiveness discards the old result. The explicit original observation time remains the decision's time. A trusted offline lab can supply historical time, but no HTTP parameter exposes this capability.

The new browser parser separately validates this contract and citation relationships. It does not weaken the old lexical parser. Both actions share cancellation and stale-result protection: input edits, identity/session changes and a later request clear old output. The browser's 30-second waiting limit is not proof of provider cancellation or a production latency service level. Source and explanation strings render as plain text, with generated internal citation links only.

## Model boundary: controlled content planning

`answers/generation.py` defines the optional asynchronous generator. No environment variable enables it and the default application/lab has no configured provider. `BedrockGenerator` is an explicitly constructed candidate adapter, not evidence of model/account selection or access.

A model may choose an order and concise/detailed layout for the server-approved claim IDs and cite the supplied exact evidence. It cannot return arbitrary prose, add a proposition, change a threshold, omit required claims or execute an action. The server validates the plan and renders its own unchanged clauses from a private catalog. This intentionally limited contribution is not unrestricted model-written explanation or semantic entailment validation. Template-versus-real-model usefulness still needs an approved, prospective experiment and real rubric judgments.

The worker uses pinned `langchain-core` prompts and `langchain-aws` `ChatBedrockConverse.with_structured_output` with explicit `function_calling` and local parsing. The output-only `DraftPlan` schema is not an executed business tool. The candidate Nova Lite route does not provide native structured output; client parsing must not be represented as that provider feature. See [LangChain Bedrock integration](https://docs.langchain.com/oss/python/integrations/chat/bedrock) and [AWS Nova Lite capabilities](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html).

The candidate adapter fixes `apac.amazon.nova-lite-v1:0` from Singapore. Trusted activation requires an approval reference, all declared routing destinations, a positive declared budget and a finite per-instance call allowance. Those fields do not prove approval or impose a billing-system dollar cap. No live invocation is authorized or performed by this local increment. Actual access/routing, pricing, budget and real-model comparison remain pending.

The synchronous SDK executes in a separate process with one shared local slot, a total eight-second boundary including cleanup allowance, 32 KiB input and 16 KiB output limits, and 512 maximum output tokens. Connection/read timeouts are two/five seconds and SDK total attempts one. There is no retry or fallback. Cancellation/timeout kills and reaps local work; a provider may already have processed or billed a dispatched request. Known predispatch failures report `not_started` with zero attempts and no incurred call; dispatched/uncertain failures keep the attempt and unverified cost. Usage must be exact nonnegative integers from the raw response, not fabricated zeroes or coerced booleans.

Framework callbacks, tracing and telemetry exports are explicitly disabled, including inherited tracing settings. Offline tests use the actual framework with injected SDK doubles and bounded local child processes. These checks do not establish live model behavior, output quality or cost. The six approved destination regions in the candidate configuration are a prospective routing declaration, not this account's verified route.

| Draft status | What it means |
| --- | --- |
| `not_requested` | The owner did not request optional model assistance |
| `not_configured` | No provider is configured; template remains available |
| `skipped` | The evidence gap prevents model assistance |
| `not_started` | Local predispatch guard blocked work; zero dispatched attempts |
| `generated` | A real configured adapter returned a valid supported plan; test doubles remain test evidence only |
| `rejected` | Dispatched output or metadata failed validation; no draft text returned |
| `timeout` / `unavailable` | The attempt did not produce an accepted draft; safe template remains subject to final authorization |

## Local reproduction

For a fresh browser rehearsal, start Docker Desktop and run from the migrated project root:

```bash
cd "$(git rev-parse --show-toplevel)"
bash scripts/workbench-lab.sh --port 9443
```

Wait for `Workbench ready at https://127.0.0.1:9443/workbench`. Use a separate private/guest browser context if another loopback lab is open: cookies are scoped to the host, not the port. The temporary HTTPS certificate remains self-signed; no system trust is installed. Open `/auth`, sign into the synthetic local rehearsal, then return to `/workbench`.

Use order `syn-order-000101` and `Why is my delivery delayed?`, then choose `Explain delivery status`. Expect a 12-hour rule, two version-2 policy citations, a server template and no performed effect. Requesting the optional draft displays that the model is not configured. The old `Find evidence` action remains available. `Refund this payment now` yields an evidence gap; a foreign order such as `syn-order-000002` yields the same safe unavailable response as an unknown order.

Press Ctrl+C in this lab's terminal and wait for `Owned disposable database and HTTPS certificate removed.`. Do not remove unrelated containers or close the owner's earlier lab as part of verification.

The separate fixed historical rehearsal is:

```bash
bash scripts/answer-lab.sh --prepare-protocol qa/n14-owner-protocol.json
bash scripts/answer-lab.sh --protocol qa/n14-owner-protocol.json --output qa/n14-owner-comparison.json
```

Preparation prospectively freezes the current sources and pinned public queries without a database or model call; it needs no owner-local report. The explicit run checks that freeze and uses its own disposable database and preserved synthetic variants. Existing protocol, snapshot and result paths are refused. Changed source requires a new protocol and a disclosed new run, not an overwritten result. Its template results and denied/gap cases are local evidence; the real-model comparison row stays `not_run`, with no human rubric fabricated. Public related cases do not extend the formal held-out evaluation.

## Checks and pending evidence

Run `bash scripts/check.sh` for application checks. The new real browser path uses separate owned ports:

```bash
bash scripts/test-browser.sh --config playwright.answers.config.ts
```

The pinned Chromium headless runtime must be installed in the project's ignored QA directory using the existing browser setup instructions. These tests use local synthetic identity and actual PostgreSQL, not Cognito. Relevant new checks cover exact/below thresholds, terminal states, wrong or changed evidence, malformed plans/usage, timeouts/cancellation, authority changes during generation, CSRF, old contracts, keyboard citations and mobile reflow. Genuine non-author review, owner acceptance, live provider comparison and human quality scoring are distinct pending gates.


## N19 security hardening

Enabled generation now requires a trusted conservative fixed-decimal estimated_call_usd in addition to its approved total budget. One generator atomically reserves call and estimated-dollar allowances before launch, retains failed/timeout/cancelled reservations, and rejects unknown structured tools before parsing. These are per-instance estimates, not measured charges or durable account caps. Fixed redacted rejection events contain no model/user text. See [security regression contract](security-regressions.md) for validation, lifetime, audit and live-proof limits. The default remains disabled.
