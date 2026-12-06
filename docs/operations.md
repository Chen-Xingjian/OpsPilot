# Local application observability and operations

This contract covers the N23 local increment. OpenTelemetry (OTel) is the tracing API/SDK used to represent timed operations. Runtime diagnostics are explicitly supplied to the application; ordinary application construction does not acquire an external destination or start cloud export. Existing business, authorization, confirmation and durable-worker outcomes remain authoritative. A failed or missing diagnostic sink must not turn a denied operation into success or fail an otherwise valid business operation.

CloudWatch application ingestion, metric filters, operational alarms and real notification delivery are **not implemented or verified by this local rehearsal**. Existing infrastructure source only prepares EKS control-plane/RDS logs and budget notifications. A budget notification is not a tested application alert. The cloud release and genuine human-review gates remain separate.

## Data and correlation contract

Each exported local record has schema `opspilot-telemetry-v1`:

| Field | Meaning and limit |
| --- | --- |
| `timestamp`, `duration_ms` | UTC end time and finite nonnegative elapsed duration. A durable job's enqueue latency is not its completion latency. |
| `trace_id`, `span_id`, `parent_span_id` | Server-generated OTel trace and operation identities. Requests cannot select their own trusted correlation identity. |
| `request_id` | Server-generated request identity, or `null` for work without a linked request. |
| `run_id` | Existing authorized durable run identity, or `null`; it grants no access to the run. |
| `release_id` | Explicit `git:<40hex>`, `sha256:<64hex>`, or `local-unversioned`. A working-source digest is not a reviewed Git commit or published image manifest. |
| `kind`, `name` | Fixed classifications and operation names; never an arbitrary URL, tool argument or user-supplied name. |
| `status`, `error_code` | Fixed safe outcome classifications. No exception message, stack or response body. |
| `attributes` | Allowlisted scalar version, route-template, usage and correlation fields. Unknown fields and unapproved values are excluded. |

Primary operation names include `http.request`, `model.generate`, `retrieval.search`, `retrieval.snapshot`, `agent.enqueue`, `agent.run`, `agent.step` and `tool.execute`. Version fields identify the fixed prompt, model adapter, retrieval and graph contracts. Model records distinguish `attempted`, `invocation_kind` and nullable reported input/output tokens. `attributes.rehearsal` labels every record from a rehearsal recorder. Synthetic faults and synthetic generators cannot establish actual model behavior or paid usage.

HTTP responses expose safe request/trace/release correlation headers. Browser diagnostics submit one fixed event classification through a bodyless same-origin endpoint, using a short-lived one-use server receipt from a recent request. Browser names are `browser.exception`, `browser.unhandled_rejection`, `browser.render_exception` and `browser.network_failure`. A browser record links the recent request trace; that association is not proof the request caused the browser exception. The receipt is an ingestion capability, not a session credential or authority to read business data, and is not exported in records.

The schema excludes actor, organization and session identifiers; cookies, credentials, full URLs/query strings, request/response bodies, raw prompts, retrieved text, SQL, arbitrary tool arguments and private reasoning. No root/framework logger is enabled to work around redaction. Existing LangChain/LangSmith tracing suppression remains; neither installing an SDK nor setting a legacy environment variable establishes an authorized destination. External tracing requires a separately approved synthetic-data destination, access policy and retention route, plus a bounded actual export test. Application correctness never requires LangSmith, Langfuse or another external platform.

## Local alerts and delivery evidence

`LocalAlertMonitor` consumes the canonical records through the recorder's bounded observer queue. Its default rule is **two errors or unavailable outcomes within 60 seconds** for the same kind, release and rehearsal flag. This is a local demonstration rule, not a measured production SLO (service-level objective).

- HTTP alerts consume only `http.request`; nested `backend.operation` spans do not count as additional requests. Expected request rejections such as authentication/validation 4xx outcomes do not count toward this availability rule.
- Model alerts consume only `model.generate`. Provider failures, local unavailable configurations and labelled synthetic faults retain their distinct record attributes.
- Browser alerts consume the four fixed browser classifications. They remain labelled as browser observations, not verified server failures.
- Duplicate trace/span pairs do not inflate a threshold while retained. Future events are rejected; late events outside the active window are counted as stale. Out-of-order events inside the window use their actual recorded times.
- Successful local delivery produces a `receipt-...` identifier and the exact allowlisted notification held by `MemoryAlertReceiver`. It does not prove email, paging, CloudWatch or human receipt.
- Notifications repeat at most once per 60-second cooldown for an active group. Receiver exceptions or invalid receipts are counted without exposing their details. Retrying requires a subsequent matching observation after cooldown; there is no hidden timer, scheduler or external sender.

A group becoming quiet does not prove recovery. `record_recovery(kind, release_id, trace_id, request_id, rehearsal=...)` requires a retained successful matching observation, recorded and received after the last failure. Recovery notification failure leaves `delivery_pending` true. The local browser capture intentionally emits errors only; successful page reload is separate evidence, and the browser incident is not silently marked recovered by unrelated successful HTTP traffic. Closing a real incident also requires the accountable human's verification under the [incident runbook](runbooks/incident.md).

## Retention, access and bounded resources

The default local trace buffer holds at most 512 records with a 900-second (15-minute) time-to-live (TTL), and an observer queue of the same capacity. The recorder prunes expired records when appending, inspecting its snapshot or reading `health()`. Its health view reports `records_retained`, `records_dropped`, `records_expired`, `record_ttl_seconds`, `observer_queued`, `observer_dropped`, `observer_failures` and `export_failures`. The local dashboard includes this view as `telemetry_health`; imported worker records also expire after 900 seconds and have a separate `worker_records_expired` counter. Expiration and dropping describe lost historical coverage, not healthy recovery. These are process-memory views, not durable or account-wide monitoring. Alert and usage views likewise retain at most 15 minutes of data and prune on observation or inspection. Process exit removes the remaining memory.

Alert state defaults to 32 groups, 512 duplicate-detection keys and 128 receipt records. A full duplicate-detection buffer drops new observations until keys expire rather than forgetting a recent identity and counting a replay twice. Each group keeps only the threshold-sized failure sample and eight possible recovery observations. Eviction counters explicitly identify lost coverage and unresolved incident eviction; eviction never changes an incident to recovered. The cost view holds at most 1,024 model records. Capacity and time expiration mean none of these views is a complete incident archive or billing ledger.

The local rehearsal dashboard exists only in the explicit owned loopback laboratory. It must not be installed on the ordinary cloud/application composition. The persisted `qa/` rehearsal output and curated `docs/evidence/` remain local under the repository publication policy. File evidence is not automatically expired or deleted. The Project Owner must select its retention/retain-until and any permitted export at the relevant handoff gate; those decisions remain pending. Do not delete source failures or prior owner observations merely to reduce apparent defects. Remove only a specifically identified disposable output after its evidence is no longer required; never run a blanket container, database or evidence cleanup.

## Model and infrastructure cost view

`CostLedger` reports retained observations, not prices or charges:

- `provider_attempts_observed` counts only trusted `invocation_kind=provider` records. Attempts may fail without usable billing evidence; they are not a billed-call count.
- `rehearsal_attempts_observed` counts synthetic attempts separately. `not_attempted_spans` and `unknown_invocation_spans` remain separate; neither is silently counted as a provider call.
- Reported input/output tokens come only from actual validated provider metadata. Unknown counters remain `null`; missing-call denominators show incomplete reporting. A reported zero is retained as zero. Reserved token budgets, synthetic output counts and conservative request-size estimates are not actual provider usage.
- `model.cost_usd`, `infrastructure.cost_usd` and `total_cost_usd` remain `null` because no meter, bill or verified price is supplied. Empty data is not a zero-cost result. Infrastructure inventory and billing period likewise remain `null`.

The N21 [cost model](../infra/terraform/COSTS.md) is a dated partial forecast, not this runtime's measured cost. A future real ledger must join approved provider/model/version, measured usage, dated rates and actual infrastructure inventory/billing periods without mixing forecasts and charges. Include retained logs, metrics, tracing, notification, storage, network and post-shutdown resources. This work does not approve a budget, spending cap, paid call or cloud account query.

## Reproduce the bounded local evidence

From a normal terminal, use the current local project root:

```bash
bash
cd "$(git rev-parse --show-toplevel)"
source scripts/env.sh
uv run --locked pytest -q backend/tests/observability
```

These tests include real OTel record delivery to the local receiver, negative redaction and parsing cases, duplicate/window/cooldown behavior, receiver failure, verified recovery, unknown cost fields and bounded retention. They do not require AWS credentials or external telemetry.

For the owned browser/process rehearsal, start Docker Desktop and use a fresh directory:

```bash
bash scripts/observability-lab.sh --output qa/n23-observability-first
```

The lab builds the frontend, creates its own disposable database/certificate and prints the actual local dashboard URL, by default `https://127.0.0.1:10043/__lab/observability`. Local certificate warnings are expected only for this printed loopback address. The lab offers synthetic identity and generator behavior, backend/model deadlines and browser error capture. It has no paid model call or external alert destination. The owner-facing node handoff supplies grouped exact actions and expected results; it is not necessary to repeat every automated check to understand the scope.

Inspect request/run/release IDs through the trace view, match each alert receipt to its trigger, and verify restored original operations before recording recovery. Keep browser reload evidence separate from a claimed browser-incident closure. On Control+C the lab removes its owned runtime resources and writes its summary, including source-match and cleanup results. Failed cleanup is not a pass; preserve the record and inspect only the named resources. A directory or source mismatch requires a fresh run, not overwriting the previous result.

## Future CloudWatch route: disabled and unexecuted

No application shipper or cloud notification is activated by this increment. The existing infrastructure definitions remain unchanged. Before a future cloud change:

1. Obtain exact account/environment, log destination, operator/consumer permissions, retention, costs and recipient authority. Select a minimum-scope application log route; do not install duplicate EKS-managed agents/controllers or export raw stdout indiscriminately.
2. Apply the same redacted schema and test its negative cases at the actual export boundary. Record the deployed release and target log group. Use low-cardinality metrics such as fixed kind/outcome, keeping trace/request/run/release IDs in logs rather than unique metric dimensions. AWS warns against request-ID dimensions because each unique value increases metric cardinality. [AWS metric-filter guidance](https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/FilterAndPatternSyntaxForMetricFilters.html).
3. Define actual windows, workload denominators, missing-data handling and a separate telemetry-delivery/absence signal. Missing telemetry must not silently become evidence of healthy recovery. AWS supports explicit missing-data treatment; select and test the policy for the actual signal. [AWS missing-data behavior](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/alarms-and-missing-data.html).
4. Bind the exact approved notification destination, publish policy and confirmed recipients. Trigger a harmless labelled fault through the real application and observe log arrival, metric evaluation, alert transition, actual receiver delivery and recovery. A manually forced alarm state does not prove the application ingestion path. AWS describes subscription confirmation and alarm-notification routing separately. [AWS alarm notifications](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Notify_Users_Alarm_Changes.html).
5. Retain redacted evidence, inspect residual retention/charges, complete current-revision human review and owner acceptance. Keep CloudWatch and external-platform checks pending until they actually run.

This is an activation plan, not a configured dashboard, rendered Terraform addition, confirmed subscription or operational cloud result.
