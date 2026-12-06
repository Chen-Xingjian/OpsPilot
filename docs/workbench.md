# Authorized order and evidence workbench

The **Find evidence** action on the `/workbench` React page reads an authenticated order and applicable policy passages. That action displays facts and navigable citations without generating an answer or performing an effect. The same page now also exposes separate [delivery explanations](answers.md) and [confirmed simulated follow-up](mock-tickets.md) journeys; those contracts and authority checks are not supplied by evidence search alone. The earlier fixed-identity demo remains a separate journey at `/`; its fake-answer contract is not reused as authenticated evidence.

## Server contract

`GET /api/orders/{order_id}/evidence?q=<query>&limit=5` returns `identity`, `order`, `passages`, `mode: local_lexical_vector_baseline` and `generation_status: not_run`.

One database transaction validates the current session and membership, checks the order capability and exact organization/owner, derives the policy region from that order, filters the current policy population, and ranks eligible passages. The transaction rechecks session expiry before returning. Query parameters cannot supply identity, region, historical time or an index. Duplicate and unknown parameters fail. Missing and inaccessible orders share the same non-disclosing response. The existing no-store and trusted-origin rules apply.

The response identity is a consistency check for the displayed session; it is not a client authorization grant. The backend always checks authority. The frontend validates order identity, result shape, region, effective time, model/index labels, bounded content and unique citation identities before rendering. A mismatch produces a safe failure instead of a partial answer.

Each policy passage retains document ID, version, paragraph, original line bounds, source path, source fingerprint, content fingerprint and observation time. Source fingerprints use the `sha256:` prefix; content fingerprints are raw hexadecimal digests. These fields locate and distinguish evidence; their presence does not establish the truth of a business conclusion. Source paths are displayed as text, never used as arbitrary browser destinations.

## Interaction and content boundary

The page checks the session before querying. It distinguishes unavailable sign-in configuration, signed-out state, session-check failure, loading, cancellation, timeout, role denial, unknown/unavailable order, malformed response, no policy passages and completed retrieval. An empty passage result does not authorize a guessed policy answer. The lexical baseline does not understand synonyms or Chinese semantics.

Only one query is active at a time. Cancellation and changed input invalidate older work, and late results cannot overwrite the newer view. Loss or change of identity clears previously displayed evidence. Requests use same-origin credentials and no-store caching; no credential, identity override or retained business result is stored in browser local storage.

Untrusted policy text is rendered through React text nodes. Markdown syntax, HTML and link-like text remain inert text. There is no HTML injection or Markdown parser. Citation navigation uses application-created fragment targets; the target is focusable and includes the document/version/paragraph context. Labels, visible focus, status/error announcements and keyboard-operable controls support the selected accessibility checks. These checks do not claim full WCAG conformance.

## Authentication and verification boundaries

Real configured authentication continues to use the same-origin HTTPS server and Cognito adapter. The local browser rehearsal uses a separately constructed synthetic provider and a newly owned disposable PostgreSQL database. Its status is explicitly `local_rehearsal`; it must not report a real Cognito login. Local callback/session/cookie/object/retrieval checks still execute. This mode requires trusted startup injection with loopback dependencies; no HTTP parameter or automatic failure fallback enables it.

The rehearsal neither consumes shared database settings nor performs external identity/model requests. Its short-lived local certificate is not installed in the system trust store. Local browser certificate handling applies only to the ephemeral loopback rehearsal. Real-provider verification, independent non-author human review and owner acceptance remain separate pending evidence.

Browser tests distinguish actual database-backed authorization cases from intercepted frontend fault/unsafe-content cases. Intercepted responses test rendering and state transitions; they cannot prove server authorization. Component tests are supporting evidence, not substitutes for the rendered browser journey or server denial tests.

## Run the disposable browser rehearsal

With Docker Desktop running and the locked project environment installed, run from the repository root:

```sh
bash scripts/workbench-lab.sh
```

The command builds the frontend, imports 84 frozen policy passages into its newly owned database, and starts HTTPS on 127.0.0.1:8443. Wait for `Workbench ready at https://127.0.0.1:8443/workbench`, then open that exact URL. A temporary self-signed certificate requires a browser exception for this loopback address only; do not install a system trust certificate. Select **Open sign-in page** to open `/auth`. This first navigation does not authenticate the browser. Read the account page's synthetic-identity notice, select its **Sign in** link once to start authentication, and choose **Open order workbench** after **You are signed in** appears.

Use order `syn-order-000101` and query `delivery delay promised_at follow-up hours`: the source fixture has SGD 1168.01, Singapore, shipped. Order `syn-order-000035` has MYR 1303.07, Malaysia, pending. Wrong-owner `syn-order-000001`, other-organization `syn-order-000002` and missing `syn-order-999999` all return unavailable. Citation links move focus to the original paragraph with version and source details. No generated policy conclusion is claimed.

Stop with Ctrl+C before changing the role. `bash scripts/workbench-lab.sh --actor analyst` uses a synthetic analyst; even its owned order `syn-order-000553` is denied by the capability guard. Account sign-out revokes the real local session and returns to the local account page without an external identity call. Session lifetime defaults to 1200 seconds; `--session-seconds` permits 60 through 3600.

Port, actor and session lifetime are configurable; the optional `--worker` flag also starts one owned local durable worker for confirmed simulated-ticket rehearsals. Without that explicit flag, no worker is started. `--port 8445` selects another explicit loopback port; `--skip-build` may appear first for automated checks after a current frontend build. The lab accepts no database URL or external host argument. Startup rejects co-enabled real authentication or the legacy fixed-identity demo. A port conflict fails without replacing another server. Docker failures require restoring the local engine, not switching to a shared database.

Ctrl+C/SIGTERM unwind the owned database and temporary certificate contexts. An interrupted run prints `Local workbench stopped. Check any cleanup warning above.`; retain and resolve a cleanup warning rather than inferring deletion from process exit. The local lifecycle checks separately verify that the exact owned container was removed.

## Browser verification

Playwright 1.64.1 is a pinned development dependency; it does not enter the production application. The matching Chromium headless shell resides in ignored `qa/playwright-browsers`. After installing project dependencies, install that locked browser once:

```sh
bash -c 'source scripts/env.sh; export PLAYWRIGHT_BROWSERS_PATH="$OPSPILOT_ROOT/qa/playwright-browsers"; frontend/node_modules/.bin/playwright install chromium --only-shell'
```

For this original authentication/evidence scope, run `bash scripts/test-browser.sh auth-signin.spec.ts workbench-real.spec.ts workbench-ui-faults.spec.ts`. It type-checks browser tests, rebuilds the frontend and starts separate owned service/analyst labs on 8443/8444. Use the named answer/ticket/analytics configurations in [browser verification](../tests/e2e/README.md) for later journeys; unqualified discovery includes suites whose servers are not started by the original configuration. Close earlier labs on those ports first. Existing servers are never reused. The runner uses one worker and zero retries, with traces/videos disabled to avoid recording login callback secrets. HTTPS certificate exceptions are limited to the synthetic browser-test contexts. Test output and safe screenshots remain local under ignored paths. Real Cognito, full cross-browser testing, screen-reader testing and full accessibility conformance are not established.


## Confirmed simulated follow-up

The separate simulated follow-up section adds an explicit action journey; evidence search and delivery explanations remain available. Start a prepared workflow, wait for a proposal, enter a bounded summary, preview the exact order/category/summary and current evidence/ruleset, then explicitly confirm that draft. The preview is not a created ticket. Queued/running work is not a successful business result. Only the stored committed result supplies a ticket identifier.

Run `bash scripts/workbench-lab.sh --worker --port 9643` for the complete local journey. Wait for both the owned-worker notice and `Workbench ready at https://127.0.0.1:9643/workbench`. Use the service account, order `syn-order-000101` and question `Why is my delivery delayed?`. This database contains synthetic fixtures only; the action creates a simulated follow-up ticket and never refunds a payment or contacts a customer. Close the lab with Ctrl+C; its worker is terminated and reaped before its database is removed. Existing labs are not replaced or automatically migrated.

Copy the displayed run ID before closing a tab. The saved-outcome check uses that ID and the current original session to read the durable outcome; it never resubmits an approval automatically. A changed order/question/summary clears the preview, and a new preview supersedes the old grant. Confirmation credentials and draft results stay in memory, never browser local/session storage. Closing a tab can discard the credential but does not undo committed work. Use the saved outcome rather than starting another action to investigate a lost response.

[Mock-ticket contracts and recovery](mock-tickets.md) describe the server boundary. The read-only [local MCP adapter](mcp-tools.md) is separate from this browser confirmation path.


## N17 separate operational analysis

N17 (development unit 17) adds **Operational analysis** in the workbench navigation and **Open operational analysis** on the signed-in account page. The destination `/analytics` has its own period form, session checks and aggregate response contract. Order evidence, delivery explanations and confirmed simulated tickets keep their existing workflows. An analyst's ability to read organization metrics does not unlock raw order queries or action confirmation.

Use `bash scripts/analytics-lab.sh` for a fresh analyst environment on port 9743; a previously started ordinary workbench may have no restricted analytics reader and should report unavailable rather than inventing a result. Follow the [analytics guide](analytics.md) for account-page navigation, the 111/114 versus 194/206 default comparison, permitted methodology citations and Ctrl+C cleanup. No model call or causal business explanation is introduced by this page.
