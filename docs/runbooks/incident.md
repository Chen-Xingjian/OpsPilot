# Local incident rehearsal and future response

This is a compact response procedure for the N23 observability increment. Deliberate browser exceptions and backend/model deadlines are **rehearsal faults**, not customer incidents. Local alert receipts do not prove remote notification or a human response. See [the telemetry and retention contract](../operations.md).

## Responsibility and authority

The existing Project Owner, the requesting user, remains accountable for product impact, scope, maintenance/retention and decisions about release or paid resources. This reuses the existing owner register; it does not appoint an unseen engineer, reviewer, cloud administrator or round-the-clock responder. An actual responder/contact/availability and the permitted production containment actions must be recorded before live operation. Codex may inspect approved local evidence and prepare repairs, but cannot supply human acceptance, independent review or approval to affect a cloud account.

The incident record uses: incident ID, rehearsal flag, detection time, affected release and safe trace/request/run IDs, symptoms/classification, affected/unknown scope, accountable person, observed actions/times, recovery checks, receiver receipts and unresolved obligations. Never paste tokens, cookies, passwords, prompts, customer data, raw stacks or unrestricted logs into a report or message.

## Detect

1. Inspect the actual local receipt and triggering record. Record whether delivery was successful, failed or unavailable; a configured receiver is not proof of delivery.
2. Inspect the dashboard's `telemetry_health` or recorder `health()`: retained, expired and capacity-dropped records; the configured 900-second trace TTL; observer queue/drops/failures; and export failures. Check `worker_records_expired` separately for imported worker traces. Trace pruning occurs on append, snapshot and health inspection; alert/usage views are also bounded to 15 minutes. Expired or dropped evidence means unknown historical coverage, not recovery. A normal-looking health endpoint cannot replace an affected business operation.
3. Identify the candidate with its real `release_id`. A source digest, Git commit and image manifest identify different objects; do not interchange them.

## Classify

1. Distinguish an expected authorization/validation refusal from availability failure. HTTP 4xx request rejection does not contribute to the local backend-availability alert.
2. Separate backend timeout, unavailable/rejected model output, browser exception and telemetry transport failure. A recent browser-request association is a lead, not proof of causation.
3. Preserve the real business outcome. A committed mock ticket must not be reclassified as cancelled or retried blindly; an unknown model usage field must not become zero cost. Determine whether the issue affects one request, a durable run, an entire release or an unmeasured scope.
4. If credentials or private data may have escaped, stop optional telemetry export and preserve minimal bounded evidence. Do not send more sensitive data to diagnose the suspected leak.

## Contain

1. In the owned local lab, stop injecting faults and use only its documented recovery controls. Pause new optional model attempts or external export while retaining deterministic authorization and confirmed-action rules.
2. Do not erase evidence, lower thresholds, disable security gates, reuse an expired confirmation or resubmit a possibly committed action to obtain a green result.
3. A future cloud containment or rollback requires the exact authorized target, current candidate, compatible database state and rollback plan. This runbook grants no cloud mutation, paid call or resource deletion authority.

## Recover

1. Fix the substantiated cause or restore the exact previously approved compatible candidate within the authorized environment.
2. Retry the **original affected operation** with valid authority and a new safe request identity. For the local backend deadline, the same operation must now return its successful response. For the local model deadline, an actual answer request must complete through the selected rehearsal generator. The synthetic result remains synthetic.
3. Record its successful trace after the most recent failure. Only then call the local monitor's explicit recovery method with the matching kind/release/trace/request and rehearsal flag. Window expiry, process restart, group eviction or unrelated successful traffic is not recovery.
4. A failed recovery notification remains pending even if the verified operation recovered. Retry delivery within the documented cooldown; do not fabricate a receipt. Browser reload success is separately observed; the error-only browser collector cannot silently prove all browser failures resolved.

## Verify

1. Correlate the trigger, contained scope, corrective change, successful original operation and exact local delivery/recovery receipts. Include counter/delivery gaps and retained-window limits.
2. Repeat affected authorization, cancellation, confirmation/idempotency and error/redaction checks. Confirm no duplicate business effect and no leaked input.
3. In a future approved cloud exercise, verify the full actual chain through application export, log/metric arrival, alert state, receiver delivery and restored business behavior. Neither a local test nor an AWS budget notification passes this gate.
4. Verify cleanup only for the identified owned rehearsal resources. Keep unremoved resources and continuing retention/cost duties visible. The accountable human decides whether a real incident is closed; an assistant's generated narrative is not that decision.

## Learn

Preserve the first failure, root cause, exact repair and affected retest. Record what detected it, what did not, and one bounded preventive improvement. Keep rehearsal and real incident records distinct. Reforecast work if a required fix exceeds the planned capacity; do not change historical results, threshold denominators or reviewer independence to meet a date. Evidence retention and any future external contact/notification route remain explicit owner decisions, not scheduled commitments.
