# Browser verification

These tests run the built React application in isolated headless Chromium contexts. Each selected configuration starts its own HTTPS rehearsal servers with disposable local PostgreSQL databases, actual session/business services and synthetic local identity. No Cognito or language-model request is made by these default labs.

## Setup and select the intended scope

From the repository root, the directory containing `frontend/` and `scripts/`, use the locked project toolchain and installed dependencies with Docker running. Install the browser matching the pinned Playwright package once:

```bash
bash -c 'source scripts/env.sh; export PLAYWRIGHT_BROWSERS_PATH="$OPSPILOT_ROOT/qa/playwright-browsers"; frontend/node_modules/.bin/playwright install chromium --only-shell'
```

Select the configuration or exact original files rather than using an unqualified test command. The default configuration owns only the original8443/8444 servers, while current discovery includes later suites requiring other ports.

| Scope | Command from the project root | Owned ports |
| --- | --- | --- |
| Original sign-in and order evidence | `bash scripts/test-browser.sh auth-signin.spec.ts workbench-real.spec.ts workbench-ui-faults.spec.ts` | 8443 service,8444 analyst |
| Delivery explanations and refusals | `bash scripts/test-browser.sh --config playwright.answers.config.ts` | 9543 service,9544 analyst |
| Confirmed simulated tickets and lost-response recovery | `bash scripts/test-browser.sh --config playwright.tickets.config.ts` | 9643 service with worker |
| Operational comparison and aggregate scope | `bash scripts/test-browser.sh --config playwright.analytics.config.ts` | 9743 analyst,9744 service |

Stop your manually started labs on those ports before running the selected command. The script type-checks browser tests and builds the frontend. Playwright starts and stops the selected owned servers, refuses existing-server reuse and configures zero retries. Port conflicts, missing browser assets or failed startup remain failures, rather than a fallback to mocked services. Browser certificate exceptions apply only to these synthetic local contexts; no system trust store is modified.

A new source copy needs its own browser path under `qa/playwright-browsers`; `scripts/test-browser.sh` selects that path explicitly. Record any shared host toolchain or reused download/image cache separately from fresh installed dependencies and database state. Neither installed directories alone nor a successful build proves a browser journey passed.

## What is actually exercised

- `workbench-real.spec.ts` uses the real backend for synthetic sign-in, cookie properties, source/version/paragraph correspondence, scoped region and401/403/404 denials, keyboard navigation and selected320-pixel reflow.
- `workbench-ui-faults.spec.ts` explicitly intercepts selected responses to test rendering, cancellation, duplicate clicks, timeout and malformed/unsafe content. Those cases do not establish backend authorization.
- `answers-real.spec.ts` checks the deterministic finding and citations, unavailable optional model, unsupported-question gap and actual object/role denials.
- `tickets-real.spec.ts` checks explicit confirmation and persisted outcome, superseded preview rejection, cancelled/no-effect behavior and an injected lost confirmation response recovered without another submission.
- `analytics-real.spec.ts` checks actual analyst counts and permitted guidance, raw-order denial, invalid periods, empty/small cohorts, forged scope/SQL refusal and sign-out clearing.

Other security/observability configurations have their own documented scopes; the commands above do not imply their execution. The caller must record the actual selected configuration, source identity, result and first failure. A passing automated run is not a person's independent operation or presentation.

Browser traces, videos and automatic failure screenshots are disabled to avoid retaining session headers or callback data. Selected successful screenshots show synthetic UI content and remain in ignored local QA directories. Do not publish raw browser logs, credentials or private acceptance records. Preserve the original failure before a substantiated repair and rerun only the affected scope.

These checks do not establish genuine human review, live Cognito readiness, complete Web Content Accessibility Guidelines conformance, screen-reader behavior, browser zoom support, cross-browser compatibility or production uptime.

Primary tooling references: [Playwright installation](https://playwright.dev/docs/intro), [web server lifecycle](https://playwright.dev/docs/test-webserver), and [isolated browser contexts](https://playwright.dev/docs/api/class-browsercontext). The frontend lockfile is the version and integrity authority; no dependency upgrade is introduced by this documentation update.
