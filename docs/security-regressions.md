# Local security regression contract

N19 maps the minimum24 security scenarios to actual enforcing components and fixed test functions in `backend/tests/security/n19_matrix.json`. Parameterized actors, payloads and state variants expand into exact collected test IDs before execution. Tests are not counted as24 independent evaluations, and the public development/validation/sealed evaluation totals remain unchanged.

## Boundaries and verified behavior

Identity comes from current server sessions and memberships. Order/ticket/run scope, pre-retrieval policy filtering, exact originating sessions, action confirmation, transaction uniqueness and worker fencing remain enforced by existing domain services and PostgreSQL constraints. Prompt text, model output, client role strings and retrieved instructions never grant these permissions.

The answer model returns a closed content plan over server-supported claims. New generation guards require a trusted positive `estimated_call_usd` fixed-decimal string when enabled. The existing approved total `budget_usd` accepts finite numeric or fixed-decimal inputs, interpreted through decimal text. Booleans, nonfinite values, nonpositive amounts, excessive precision and unsupported forms are rejected. Each generator atomically reserves both a call and its conservative estimated allowance before launch. Failed launches, errors, timeouts and cancellation retain reservations because actual charges may be unknown. Concurrent reservations cannot exceed the instance allowance.

The allowance belongs to one generator lifetime. It is **not a durable process/account budget, an independently verified price estimate or a hard billing cap**. Reconstructing a generator resets its allowance; future live activation needs an approved lifetime/workload and a conservative price-bound estimate. No user prompt or model output can supply that estimate. The default remains disabled, no live activation route was added, and local tests use controlled subprocess/provider responses. A live account/model/region/cost approval remains required.

Unknown SDK tool names are rejected before framework parsing. Invalid structured output cannot add free-form claims or action tools; the final renderer still uses the immutable server claim catalog. The composed database tests submit hostile system/secret/foreign-order requests and alter policy content, including its declared content hash. Frozen source provenance still refuses altered material and records no ticket, job, run, confirmation or business audit effect.

## Redacted rejection audit

`app.security.audit` emits one canonical JSON classification: schema version, fixed event name, boundary and allowlisted reason. It accepts no request text, raw tool name, argument, exception, prompt, order, token, database URL or credential field. Unknown classifications are rejected without rendering their input.

The local Model Context Protocol (MCP) adapter keeps dependency logging suppressed and its standard-output transport unchanged. Its host reads child standard error through a bounded filter, accepts only canonical permitted MCP audit records, and discards all other text, extra properties, malformed JSON and oversized lines. Forwarding is capped at64 events per connection, while the pipe continues draining within bounded buffers. Shutdown does not wait indefinitely for an inherited writer. Ordinary lookup subprocess diagnostics remain discarded.

These records are process diagnostics, **not authenticated provenance, an append-only database audit ledger or guaranteed delivery when the sink is closed**. Refusal remains refusal when diagnostic delivery fails. Operational retention, correlation and external export remain separate future work; no tracing service or telemetry export was enabled.

## Reproducible local run

From the active local project root, with locked dependencies available:

```sh
bash scripts/security-lab.sh --audit
```

This only checks the fixed mapping; it does not start Docker or prove behavior. For actual execution, start Docker Desktop and choose a new result directory:

```sh
bash scripts/security-lab.sh --output qa/n19-security-first
```

The runner refuses existing directories and symbolic-link aliases. Browser artifacts are written under that fresh run directory as `browser-artifacts/`; a new run does not clear the default or an earlier run's browser results. It records source fingerprints before collection, expands every selected function into exact parameterized IDs, and records the execution plan before starting an owned database. Missing, duplicate, skipped, expected-failure, setup-failure or teardown-failure cases cannot pass. There are no automatic test or browser retries.

Ambient test selection/plugins and application/provider/tracing overrides are removed from verification children. The only test database URL is supplied by the owned local database wrapper. Test stdout and stderr are retained with database credentials redacted; raw sensitive input is never added to audit metadata.

The Python suite has a600-second bound. A fresh frontend build is required and checked before the browser phase; its two owned loopback servers use that exact build. The browser phase has a300-second bound. Timeout/interruption is failure even if the child has written a report and later exits zero. Required resource cleanup is separate from test timing. Source changes during a run invalidate completion.

Read `summary.json`, command records and individual test reports. `local_result: passed` requires all mapped local checks, a valid current build/browser report, unchanged source and confirmed database removal. `hard_security_release_gate` remains blocked because pending obligations cannot be filled by local success. An interrupted/setup-failed run still retains all24 scenario rows. Original attempts are never overwritten; a subsequent repair uses a new directory.

## Browser evidence scope

Two actual loopback HTTPS browser cases verify session-cookie flags, script-inaccessible credentials and cross-origin requests. The target API is not intercepted. A second real local HTTPS document supplies the requesting origin. An opaque/null-origin form rejection, an explicit different-Origin request with valid anti-CSRF credentials, and actual browser preflight denial are separate observations; browser local-network or source-page content-policy blocking alone cannot prove server enforcement.

Three rendering checks cover answer/model/policy strings, a genuinely saved unconfirmed ticket proposal summary, and analytics guidance/provenance. Answer and analytics adversarial responses are clearly labelled intercepted UI fixtures; they test actual components, not server authorization. Strings must remain inert text with no executable HTML, script, dangerous links, session disclosure or new business effect. The ticket proposal uses actual authenticated local persistence; no ticket is confirmed by that rendering test.

## Pending obligations

- **S09:** Current capabilities reject forged elevation, but no separate admin-only API exists. An absent route does not prove the authorization of a future administration feature.
- **S22:** Local HTTPS cookies, CORS and Origin/CSRF proof do not verify production ingress, TLS termination, trusted proxies or deployed settings.
- **S24:** Production configuration fails closed for development identity, and the current read-only workflows contain no deployment identity. Actual cloud/fork-PR privilege rejection requires a separately authorized real environment and effective policy evidence.
- Genuine non-author human technical review, owner acceptance, live identity/model/cloud requirements and independent sealed custody retain their own gates. Supplemental agent review is not human approval.

All24 security requirements remain mandatory at their actual release gate. Neither a high average answer score nor a partial local suite can waive an authorization, idempotency or isolated-evaluation breach.
