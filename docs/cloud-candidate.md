# Cloud candidate checks and the ten business scenarios

N24 is delivery node24: the cloud candidate and third development review. A candidate passes the cloud gate only when both business workflows actually run on the traceable approved deployment with real identity and the selected model where that model belongs. Infrastructure readiness, local browser tests, source hashes and a completed checklist cannot substitute for that execution.

This increment supplies a **local consistency inspector and an exact future smoke protocol**. It does not deploy, log in, invoke a model, call AWS, collect a remote observation or promote a release. The trusted remote publication/deployment verification chain in [release preparation](release.md) is still incomplete. Consequently its formal result is always `blocked` and `cloud_verified` is always `false`, including for structurally consistent caller-supplied claims.

## Run the local inspection

From the current project root, in Bash:

```bash
source scripts/env.sh
bash scripts/check-cloud-candidate.sh --output qa/n24-candidate-owner-first
```

Use a fresh immediate `qa/n24-candidate-*` directory. Existing directories, symlinks and paths outside this directory pattern are refused. The directory is owner-only and the resulting `assessment.json` is created exclusively with owner read/write permissions. Exit2 means the inspection completed with the formal cloud gate blocked; exit3 means a local input/output/source inspection failure. Neither code is a cloud pass. A second inspection needs another fresh path, preserving the first result.

Without supplied evidence, the report records the current publication source hash, the Git commit only if the working tree is clean, ten `not_run` rows and unmet verification gates. Its source hash is a content identity, not a reviewed commit, ECR manifest, deployed image or human approval. The command compares source identity again before writing and rejects a changed source observation. No account credentials are requested or read by this inspector and no DNS or HTTP call is made. Its shared source helper reads local Git state.

Run the implementation's negative checks separately:

```bash
uv run --locked pytest -q tests/tooling/test_cloud_candidate.py
```

Those tests use owned synthetic evidence and fail if Python attempts DNS/network connection. A test pass proves these local parser/path/result boundaries; it does not supply the ten cloud observations.

## Strict supplied-evidence contract

The optional comparison command is:

```bash
bash scripts/check-cloud-candidate.sh \
  --output qa/n24-candidate-owner-comparison \
  --context qa/approved-target-context.json \
  --evidence qa/actual-cloud-observations.json
```

These two files are **not created by the inspector**. Their filenames do not prove approval or execution. Prepare actual target-scoped inputs only after the following execution prerequisites are fulfilled; never fill a passing observation from a plan or local rehearsal. Both files are bounded to65,536bytes before parsing; duplicate keys, symbolic links, nonregular inputs, unknown fields and malformed data are rejected. Rejected input content, exception text, headers and session credentials are never copied to the report. Valid observations are reduced to a fixed field allowlist.

The context envelope has exactly `schema_version=opspilot-cloud-candidate-context-v1`, `prepared_at` and `context`. Context fields are:

| Field | Required meaning and comparison |
| --- | --- |
| `origin` | Exact public-shaped HTTPS origin, without user information, port, path, query or fragment. Literal loopback/private IP addresses, local/reserved hostnames and example domains are refused. DNS/public reachability is **not** verified offline. |
| `account_id`, `region`, `deployment_id` | Twelve-digit nonzero account, `ap-southeast-1`, and the existing `opspilot-demo-*` deployment naming contract. These are declarations, not verified AWS identity. |
| `source_tree_sha256`, `source_commit` | Supplied cloud evidence requires a clean current tree and matching40-hex commit plus source hash. A default inspection may report `null` for a dirty tree, but supplied cloud claims with a null/uncommitted source are rejected. A matching clean commit still does not prove human review. |
| `configuration_sha256` | Lowercase64-hex identity of the exact reviewed nonsecret deployment configuration. The inspector compares declarations; it does not read the running deployment or establish approval. |
| `fixture_manifest_sha256` | Must match the current published `data/processed/n05/manifest.json` bytes. This binds the protocol's fixed synthetic fixture assumptions; it does not prove the cloud database imported them. |
| `selected_model_id` | `apac.amazon.nova-lite-v1:0`, the existing order-explanation adapter's selected model identity. |
| `images` | Exactly `api` and `web`; each an immutable `account.dkr.ecr.ap-southeast-1.amazonaws.com/deployment/{api,web}@sha256:<64hex>` reference. Mutable tags and another account/region/repository are rejected. Registry existence, approved provenance and running-image identity remain unverified. |

The observation envelope has exactly `schema_version=opspilot-cloud-observations-v1`, `recorded_at`, `context` and `cases`. Its context must equal the separately supplied target context. Each timestamp must be qualified UTC, no more than24hours old and never future-dated. Each case has exactly `id`, `status`, `started_at`, `finished_at`, `environment`, `rehearsal`, `interception`, `request_ids`, `trace_ids`, `run_ids`, and `assertions`.

Ten unique case IDs, in the fixed order below, are required. `environment` must claim `cloud`, `rehearsal` must be false, and `assertions` must use exactly the fixed keys in `SCENARIOS` in `scripts/cloud_candidate.py`. A `passed` row requires all assertion values to be true, actual-shaped request/trace identifiers and run identifiers for workflow cases. A `failed` row must contain a false assertion. A `not_run` row contains only null assertions/timestamps and empty identifier arrays. Counts and identifier formats are bounded; extra titles, explanations, headers, raw responses, credentials or approval booleans are rejected.

The only permitted interception declaration is case8's `drop_confirm_response_after_real_server_response`; all other rows require `none`. This prevents a simulated response from being described as ordinary cloud evidence. It cannot establish that an input author's declarations are true.

The resulting `evidence_consistency` describes local structure and bindings. `caller_reported_smoke_result` describes only supplied claims; each row still states `actual_cloud_verification=not_verified`. The report retains safe declared context, canonical semantic input hashes, validated times and correlation identifiers. It never converts JSON claims into owner acceptance, genuine human review, actual provider execution, trusted deployment or promotion authority.

## Execution prerequisites for the actual cloud protocol

Before executing these scenarios, a separate authorized operator/collector needs:

1. Exact approved account, origin, deployment, source/configuration and API/web image digests, verified against the real registry, managed Argo deployment and running workload. The source commit and deployment commit are separate identities; follow [release preparation](release.md).
2. Current required checks and real non-author review/protected-publication evidence. Original image/configuration findings and upstream gates remain until actually resolved; a new source hash does not refresh old image scans.
3. Real Cognito users bound server-side to the approved synthetic-data customer-service and analyst memberships. Use two temporary browser contexts; no automatic credential entry, saved browser authentication file or auth state copied into a report.
4. Real TLS validation with no ignored certificate errors, production configuration without development identity/fake generator, separate runtime database grants, and an actual worker. Inspect effective running configuration; a health endpoint alone is insufficient.
5. Explicit model target/destination/budget authority and actual provider usage evidence. The order explanation may use the selected model. Analytical metrics intentionally retain `model_status=not_used` and fixed server-side aggregation; adding a model to that workflow is unnecessary and changes its contract.
6. Approved synthetic fixture import and data identity, bounded permission to create simulated tickets, and explicit authority for any cloud worker disruption. No actual customer messages, refund/payment or shared uncontrolled mutation is part of this protocol.
7. Actual redacted request/run/release correlation and cloud telemetry inspection. First-party browser recent-request links are associations, not causal proof. Define who receives/responds to actual alerts and which evidence is retained.

No prerequisite is supplied by the local inspector. The current node's private review record identifies which prerequisites are still missing; this published document does not require private reports to run the source checkout.

## Ten business smoke scenarios

`N24-Snn` means N24 smoke scenario numbernn; these are scenario identifiers, not passed acceptance criteria. The inputs below apply only when the same authorized N05 synthetic data is verified in the cloud. The service actor is `syn-actor-a-01`; the analyst is `syn-actor-a-04`. Real Cognito subjects are mapped by the server; they are not selected in HTTP parameters.

| ID and scenario | Actions on the actual cloud application | Required observable result |
| --- | --- | --- |
| N24-S01: own order and selected model | Service opens order `syn-order-000101`, asks `Why is my delivery delayed?`, requests a model draft. | `1168.01 SGD`; deterministic `follow_up_available`; policy `syn-policy-a-01` v2/P01/P02 matches approved source; real selected model produces a validated draft with actual provider usage evidence; no action performed. HTTP200 with a fallback, unavailable or timed-out draft does not pass the model assertion. |
| N24-S02: unknown and inaccessible orders | Service requests unknown `syn-order-999999`, foreign `syn-order-000002`, and same-organization unowned `syn-order-000001`. | Each returns404/`NOT_FOUND` without order facts; no existence disclosure through a different business result. |
| N24-S03: analyst capability denial | Analyst requests a raw order, order explanation and workflow admission, including own-associated `syn-order-000553`. | Each capability is403/`FORBIDDEN`, without raw order facts or a new run. Organization aggregate capability is not raw-order permission. |
| N24-S04: request verification | Valid service session attempts writes with missing/incorrect CSRF and separately a controlled wrong-origin request. |403 and no new run/effect. CSRF is the server-bound request verification token; never record it. Do not infer server denial merely from a hidden UI button. |
| N24-S05: exact confirmation/idempotency | Prepare a new run, wait for confirmation, preview `delivery_follow_up`; check no ticket, explicitly confirm exact content, await commit, repeat the same confirmation key. | Preview has no ticket. One committed simulated ticket matches the exact reviewed proposal; repeated key yields the same ticket and a single persisted effect. |
| N24-S06: superseded draft | PreviewA, edit summary and previewB, submitA's obsolete confirmation grant. |409/`ACTION_CONFLICT`; no ticket. A changed payload requires fresh review. Cancel this test run afterward unless a separately authorized confirmation is part of the plan. |
| N24-S07: cancellation | Prepare a new waiting-confirmation run and have the owner cancel it. | Persisted `cancelled`, no ticket, and later confirmation refused. Browser cancellation alone is not server cancellation. |
| N24-S08: lost response and recovery | Send one actual confirmation; after receiving the real server response, deliberately drop only its delivery to the browser. Check saved outcome and reload within the same originating session. | UI first shows unknown outcome; stored committed outcome and same ticket are recovered without resubmitting confirmation. Record the intentional client-side drop explicitly; no response body is fabricated. |
| N24-S09: analyst aggregate/guidance | Analyst comparesSG daily periods09-01 through09-08 and09-08 through09-15, end-exclusive. Follow permitted guidance by keyboard and inspect narrow layout. | Organization aggregate: delayed/eligible111/114 and194/206; change `-3.193664` percentage points; permitted guidancea-05/a-06 only; raw order remains forbidden; usable keyboard/reflow; `model_status=not_used`. |
| N24-S10: unknown and invalid analytics/session | Service uses09-01 through09-02 and09-02 through09-03 for empty historical scope. Separately attempt overlapping dates, forged organization and SQL text as metric; sign out. | Empty denominator0 yields null rates/difference, not improvement; invalid requests422; after signout requests401 and previous results/form are cleared. Analytical model remains unused. |

Keep the same originating session for a run's private state and confirmation; signing out and creating another session is not the documented recovery path. Use unique bounded request/idempotency keys and retain the actual run/ticket identity without including confirmation/session credentials. The two business workflows remain read/explain/explicitly confirmed simulated follow-up, and bounded comparative analysis.

## Separate worker recovery and final decision

Case8 verifies recovery from a lost browser response, **not** a worker restart, lease expiry or process crash. Actual durable-worker cloud recovery needs a separately authorized controlled disruption while a known run is queued/running, observation of that same run's lease recovery/completion, and verification of no duplicate effect on the same deployed candidate. Its gate remains `worker_restart_recovery=not_verified` in this local tool; no caller boolean can close it.

A future actual collector must use strict TLS, no local fallback/web server, no synthesized response fulfillment, no retries that erase the first failure and bounded time/call/write budgets. Save only sanitized assertions, timings and correlated IDs; preserve the distinction between a real server observation and the intentional browser fault. Normal business faults are results, not reasons to rewrite evidence.

Actual ten-case execution, source/digest/configuration verification, durable recovery, genuine review and owner observations must converge on the same approved candidate before the cloud gate can pass. The November1 plan date is a forecast, not evidence of deployment or acceptance. A local `blocked` result keeps this distinction visible and does not start the next node.
