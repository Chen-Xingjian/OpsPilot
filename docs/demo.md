# Reproduction and five-minute portfolio demonstration

This is a prepared English demonstration script for the existing local application. It is not a recording of a person delivering it, an independent learning assessment or a production-customer story. Run the preparation before starting the five-minute narration. The [claim-to-evidence map](portfolio-evidence.md) separates implementation, historical measurements, current reproduction and missing evidence.

## Prepare the two local journeys

From the repository root, with the pinned tools and Docker running:

```bash
bash scripts/setup.sh
```

In one terminal start the service journey:

```bash
bash scripts/workbench-lab.sh --worker --port 9643
```

Wait for the worker-started notice and `Workbench ready at https://127.0.0.1:9643/workbench`. Open `https://127.0.0.1:9643/auth`, allow only this local temporary certificate and select **Sign in** on the account page. Expect **You are signed in**, organization `syn-org-a`, role `service` and actor `syn-actor-a-01`. Select **Open order workbench**; **Your session is active** and the form must appear.

In another terminal start the analyst journey:

```bash
bash scripts/analytics-lab.sh
```

Wait for `Restricted analytics reader ready; aggregate queries only.` and the workbench-ready message on `9743`. Open `https://127.0.0.1:9743/auth` in a different browser profile or genuinely isolated context, sign in, then select **Open operational analysis**. Expect organization `syn-org-a` and role `analyst`. Separate tabs alone do not isolate cookies, because cookies are scoped to the host rather than the port. A regular window and an isolated guest profile are suitable; two windows of the same profile may share state.

All inputs below are frozen synthetic examples. Leave **Include model-assisted draft** unchecked. The local default has no configured model; checking it shows that absence rather than silently creating a live call. Starting both labs does not make analytics available in every pre-existing workbench instance.

## Exact actions and expected outcomes

| Step | Action | Expected observation and meaning |
| --- | --- | --- |
| 1. Inspect one order | In the service workbench enter `syn-order-000101` and `Why is my delivery delayed?`. Select **Explain delivery status**. | **Delivery explanation ready**, **Follow-up can be proposed**, SGD `1168.01`, and policy `syn-policy-a-01`, version `2`, paragraphs `P01` and `P02`. The verified rule uses a 12-hour threshold. No ticket or customer action has happened. |
| 2. Prepare an action | Select **Prepare simulated follow-up**. Wait for **Prepare the simulated ticket draft**. Enter `Review this synthetic delayed delivery.` in **Ticket summary** and select **Preview exact ticket**. | **Review the exact simulated ticket** displays the exact payload and evidence/ruleset context. A preview is not a committed ticket. Copy the **Saved run ID** for the next step; IDs are generated per run. |
| 3. Confirm and recover the outcome | Select **Confirm simulated ticket** once. Wait for **Simulated ticket committed** and note its ticket ID. Reload the page, paste the saved run ID, then select **Check saved outcome**. | The same persisted ticket ID returns under the original valid session. The outcome lookup does not resubmit approval. Do not start another action to investigate a lost reply. Closing this lab later removes its disposable database and these synthetic tickets. |
| 4. Show an evidence boundary | Change the question to `Refund this payment now` and choose **Explain delivery status**. | **More evidence is needed**; no refund, ticket or customer action is performed by this answer request. It does not undo the earlier committed ticket. Restore the supported question before other examples. |
| 5. Optional object denial | Change the order to `syn-order-000002`, keep the supported question and choose **Explain delivery status**. | **Order unavailable**, with no foreign-order facts. Unknown `syn-order-999999` shares the non-disclosing result. |
| 6. Compare authorized cohorts | In the separate analyst page keep region Singapore, baseline `2026-09-01` to `2026-09-08`, current `2026-09-08` to `2026-09-15`; select **Compare periods**. End dates are exclusive. | **Comparison ready**: `111 / 114` and `194 / 206`, displayed rates `97.3684%` and `94.1748%`, and `-3.193664 percentage points`. The same fixed cutoff `2026-10-01T00:00:00Z` applies. General permitted sources are `syn-policy-a-05` and `syn-policy-a-06`; no carrier or staffing cause is established. |
| 7. Show the scope limit | Explain why analyst aggregate access does not authorize raw orders. For an actual request, use the existing analyst browser check described below. | The analyst's own raw order `syn-order-000553` is denied with status `403` by the real backend. A chart is not a new data-access grant. No console token copying is needed for the manual demo. |

If a request fails, preserve the displayed state and final terminal lines. Check that the correct lab and browser context are in use, the session has not expired, Docker is running and the requested port is free. Do not replace an unavailable result with a guessed zero, use another user's context or repeatedly approve a task. If a draft expires or changes, obtain a fresh preview and explicit confirmation.

## Five-minute English narration

The times are a presentation plan, not measured completion times. Use the prepared pages; omit the optional object-denial click if needed without implying it ran. A real personal rehearsal must record its actual date, source revision, duration, assistance and outcomes separately.

| Time | Show | Suggested narration |
| --- | --- | --- |
| 0:00–0:30 | Two signed-in local pages | “OpsPilot investigates fulfillment exceptions and compares operational cohorts. These are synthetic orders and local rehearsal identities. It does not contact customers, issue refunds or claim production deployment. I will show one supported inquiry through to a persisted simulated outcome, then an analytical limit.” |
| 0:30–1:20 | Service explanation and versioned citations | “The server checks my session, organization, role and order ownership before reading evidence. The policy rule and time calculation are deterministic. This order supports proposing a follow-up; the cited version and paragraphs are visible. The optional model is disabled here. A citation locates evidence; it is not automatic proof that an arbitrary generated claim is true.” |
| 1:20–2:15 | Exact preview, explicit confirmation, saved outcome | “The proposal has no effect until I approve this exact draft. A worker continues the persisted workflow, and the ticket, audit and action result commit together. Reloading and checking the saved run returns the same result. This demonstrates local mock-action persistence; it is not a guarantee about external payments.” |
| 2:15–2:45 | Unsupported refund question | “This unsupported request produces an explicit evidence gap. The system does not invent refund authority. The refusal belongs to this request and does not reverse the earlier committed ticket.” |
| 2:45–3:35 | Analyst comparison | “The analyst sees organization aggregates, not raw orders. Both numerator and denominator are shown. The difference is minus 3.193664 percentage points, not a relative percent reduction. These fixed historical synthetic cohorts cannot show that an operational intervention caused improvement. Only permitted methodology guidance is available.” |
| 3:35–4:10 | Historical comparison row in the evidence map | “In a small historical development comparison, trained semantic retrieval found the two labelled passages missed by lexical methods: 12 of 12 versus 10 of 12. Fusion also achieved 12 of 12, so there was no observed recall gain from fusion. These public development cases are not held-out accuracy, live-model answer quality or a universal ranking result. This separate experiment is not the web page's retrieval mode.” |
| 4:10–5:00 | Recovery finding and limits in the evidence map | “A real local restore attempt failed during verification; a separate diagnostic reproduced equivalent constraint-text rewrites. Review also found that omitting database privileges could restore unintended public execution. The repair preserves and checks effective permissions, and a later declared restore passed with the first failure retained. That is a local engineering incident, not a production outage. Current cloud proof, outstanding security findings and genuine human review remain separate. My independent reproduction and explanation must be recorded rather than inferred from generated code.” |

## Reproduce the documented behavior automatically

These are automation commands, not a substitute for the person's presentation or independent attempt. Stop any manual labs on their listed ports first. From the project root:

```bash
bash -c 'source scripts/env.sh; export PLAYWRIGHT_BROWSERS_PATH="$OPSPILOT_ROOT/qa/playwright-browsers"; frontend/node_modules/.bin/playwright install chromium --only-shell'
bash scripts/test-browser.sh --config playwright.answers.config.ts
bash scripts/test-browser.sh --config playwright.tickets.config.ts
bash scripts/test-browser.sh --config playwright.analytics.config.ts
```

The answer configuration owns ports `9543/9544`, tickets `9643`, and analytics `9743/9744`. They use actual local PostgreSQL and synthetic sign-in with separate browser contexts. The ticket suite also deliberately drops an already submitted confirmation response and checks stored-outcome recovery without another submission; label that case as injected failure. The analytics suite checks the raw-order denial, small and empty cohorts and rejected client-supplied scope. Intercepted rendering cases remain distinct from backend enforcement.

The wrapper type-checks all browser tests, builds the frontend and starts the selected configuration's own servers. No existing server is reused and no test retry is configured. Missing tools/browser bytes, port conflicts, failed assertions and cleanup errors remain failures. Keep the original attempt before any substantiated repair. [Browser verification](../tests/e2e/README.md) and [development setup](DEVELOPMENT.md) explain prerequisites and report locations.

A separately scoped restoration can be reproduced with a fresh output path:

```bash
bash scripts/restore-lab.sh --output qa/n28-restore-demo-first
```

The existing restore helper requires an immediate `qa/n28-restore-*` directory even when invoked during this demonstration; keep that fixed prefix and choose a fresh suffix. That command creates only owned synthetic source/target databases and temporary raw archives. It deliberately rejects one damaged archive, restores the original into another empty target and verifies data, effective permissions and two interrupted task scenarios. Exit `0` means this run completed its checks and owned cleanup; a nonzero result must be retained. An existing output is refused rather than overwritten. See [restore](runbooks/restore.md) for targets and limits; running it now does not reproduce the original implementation defect, because the repaired source is used.

## Design trade-offs to explain

1. **Why deterministic rules around the model?** Authorization, thresholds, SQL and action effects require bounded server authority. The optional model can select a constrained content plan from server-approved claims. Its useful contribution and cost still require real provider execution and prospective human scoring; the current local demo does not establish them.
2. **Why a modular monolith and one durable worker?** Shared contracts and one atomic database boundary keep this bounded project reproducible. Separate worker execution enables persistence, leases and recovery without introducing another backend or an open-ended multi-agent system. A different scale could require different operational choices; this project does not measure that threshold.
3. **Why keep the template and lexical baseline?** They provide explicit controls. Better development retrieval recall does not prove generated-answer correctness, user usefulness or production latency. Fusion's lack of observed gain must remain visible.
4. **Why does a persisted result matter more than a success banner?** A response can be lost after a commit. Checking the same run's stored result avoids blind resubmission. Restoring an old backup can still lose external-effect records, so external systems would need reconciliation.
5. **What can honestly be claimed personally?** Separate inspected/generated implementation, automated operations, the owner's recorded observations and any independent change or explanation. An unperformed personal attempt remains pending.

## Cleanup and handoff

Press Ctrl+C in both manually started labs and inspect cleanup messages. Their owned workers, database instances and certificates should be removed; any warning requires follow-up using that run's ownership record. Automated browser configurations stop their own servers. Raw restore backups are deleted at invocation end; sanitized measurements and failure records remain local. Do not run global Docker cleanup or delete a pre-existing workbench.

Private learning and acceptance records are maintained separately from this public script. No recorded narration, personal competence, production experience, live-model benefit or owner acceptance is supplied by this document.
