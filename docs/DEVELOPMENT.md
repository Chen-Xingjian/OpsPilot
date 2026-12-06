# Local development

## Current entrypoint, 2026-11-02

For the current two-journey application, start with the [README](../README.md) and [five-minute demo](demo.md). Use `bash scripts/workbench-lab.sh --worker --port 9643` for authenticated evidence, deterministic explanations and explicitly confirmed simulated tickets, and `bash scripts/analytics-lab.sh` for the separate analyst page on9743. Both commands own fresh synthetic PostgreSQL state and temporary local HTTPS; they make no live model or identity-provider calls. Use separate browser profiles/contexts because host cookies are not isolated by port. Ctrl+C stops only each command's owned resources.

The sections below retain increment-specific history. The two-server development mode is the earlier fixed-identity fixture; it is not the current authenticated ticket demonstration. The [architecture status addendum](architecture.md) distinguishes implemented local layers from the cloud target. The [claim-to-evidence map](portfolio-evidence.md) distinguishes historical measurements, current reproduction and personal evidence.

For the demo's actual browser checks use the named configurations below after the locked Chromium installation. The unqualified browser command discovers more suites than its original two-server configuration starts.

```bash
bash scripts/test-browser.sh --config playwright.answers.config.ts
bash scripts/test-browser.sh --config playwright.tickets.config.ts
bash scripts/test-browser.sh --config playwright.analytics.config.ts
```

Stop manual labs on the selected ports first; [browser verification](../tests/e2e/README.md) lists exact ports and expectations. The complete `bash scripts/check.sh` remains required for application changes; known advisory findings retain a failing overall result even when functional tests pass. Do not interpret documentation-only work or a selected browser pass as a fresh scan of images, cloud resources or every application control.


N03 established the FastAPI/React skeleton; N06 adds an explicitly enabled local synthetic order/evidence/fake-answer demonstration. `GET /api/health` retains its liveness-only contract. Direct application startup defaults to health and an unconfigured authentication status; the development script enables the bounded business demo described below. Real Cognito login, live model and cloud readiness remain unproved. N08 adds optional PostgreSQL-backed authentication; N09 adds guarded business reads in that authenticated mode. See the dedicated [HTTPS authentication](authentication.md) and [business authorization](access-control.md) runbooks. Chinese reading versions remain owner-local.

## Tools and installation

Use Python **3.13.16**, uv **0.12.23**, Node **24.22.1**, and npm **11.19.1**. Version files and exact direct dependency pins accompany `uv.lock` and `frontend/package-lock.json`. The lockfiles include transitive versions and download hashes. New environments still need trusted package registries, compatible operating systems and network access; lockfiles do not prove security or identical operating systems.

On this Mac, the tools are isolated under ignored `qa/tooling`, `qa/tools` and `qa/python`; the shell helpers select them without changing the global shell configuration. On another machine, install these exact tools from official sources or use the prepared CI workflow. Then, from the project root:

```sh
bash scripts/setup.sh
bash -c 'source scripts/env.sh; uv run --locked python -m scripts.setup_container_tools'
bash scripts/check.sh
```

The full application check includes offline Helm manifest tests and expects the pinned executable at `qa/n20-tools/bin/helm`. The separate tool-setup command above installs/verifies the existing Helm/kind/Trivy bundle on supported platforms. It does not create a cluster, apply infrastructure or scan images. A fresh checkout without this step fails those tests even if the interactive application works. Preserve that failure; do not skip the manifest tests. Missing tool bytes need public network access.

Setup uses `uv sync --locked` and `npm ci --ignore-scripts`. Neither may silently update the locks. Dependency installation scripts are disabled; the actual frontend build verifies that the selected toolchain works with this restriction. `check.sh` checks tool versions, Python lint/format/types/API tests, frontend lint/types/tests/build, selected-file secret detection, pip-audit and npm audit. Scanner errors and findings fail the gate. Audits require network access and report the advisory data available at execution time. Inspect dependency changes before explicitly regenerating a lock; do not use forced automatic upgrades to conceal a failure.

Secret detection scans Git-selected tracked and untracked publishable files. It keeps all detectors and classifies only individual known JSON provenance values: declared historical file hashes, content-verified embedded snapshot hashes, and escaped historical environment paths. Declared hashes are not integrity-verified by the scanner. These classifications do not exclude entire files or password fields; snapshot contents remain scanned. Scanner warnings, nonregular/unreadable inputs and malformed results fail. Binary formats and ignored local files need their own publication/data review; this is not an exhaustive secret guarantee.

The source helper `scripts/env.sh` is Bash-specific and used by the scripts; invoke the entrypoints with `bash`, including from zsh. No credentials are required, and no `.env` file is automatically loaded. `.env.example` documents development and optional authentication process variables; `.gitignore` excludes local credential files.

## Run the local increment

In one terminal:

```sh
bash scripts/dev-backend.sh
```

In a second terminal:

```sh
bash scripts/dev-frontend.sh
```

Open `http://127.0.0.1:5173/`. The Vite development proxy forwards `/api` to `http://127.0.0.1:8000`. Both servers bind to loopback. The page displays a pending, valid-response or unavailable state. Stop the backend with Ctrl+C and select **Check again** to verify the unavailable state; restart it and check again to recover. Stop both terminals with Ctrl+C when finished. An occupied port is a startup error; the frontend does not silently choose a different one.

The health contract is:

```json
{"status":"ok","service":"opspilot-api","version":"0.1.0","scope":"skeleton"}
```

Invalid JSON, wrong response fields, unsuccessful HTTP responses and timeouts cannot produce a connected state. Public API schema/docs describe the enabled routes: health and unconfigured authentication by default, plus the read-only order route in opted-in development mode or scoped business reads when Cognito authentication is configured. The demo has no real identity provider or external model client. The supplied server scripts disable access logs; the application also strips query strings from Uvicorn access records to protect callback codes. Do not send credentials in arbitrary URLs. Deployment hardening remains due when deployment exists.

## Checks and review

Run `bash scripts/check.sh` for application changes and `bash infra/proof/check.sh` for affected infrastructure. With both development services running, `uv run --locked python tests/smoke/check_local_slice.py` exercises the real backend and frontend proxy. Source `scripts/env.sh` from Bash first if using workspace-local tools.

The application workflow uses `app-checks`; the infrastructure workflow uses `proof-checks`. Their actual remote results and branch enforcement must be verified before a protected merge. Real non-author technical review and owner acceptance remain separate requirements. See [Contributing](../CONTRIBUTING.md).

The owner keeps development-kit state, reports and their separate integrity checks locally. They are ignored by Git and are not prerequisites for running this checkout. The repository is connected to `Chen-Xingjian/OpsPilot_6Week_Kit`; uploading the existing development branch is not approval of the implementation.

Source references: [uv locked sync](https://docs.astral.sh/uv/concepts/projects/sync/), [Node 24.21.0 release](https://nodejs.org/en/blog/release/v24.21.0), [npm ci](https://docs.npmjs.com/cli/v11/commands/npm-ci), [Starlette TestClient](https://starlette.dev/testclient/). The current Starlette test client uses httpx2; the first deprecated-httpx failure is retained in N03 evidence.

## N05 data preparation

The same `scripts/check.sh` now includes data lint/type checks, independent data tests, `python -m data.generate --output data/processed/n05 --check` and `python -m data.validate data/processed/n05` under locked uv. See [data reproduction](../data/README.md) and the [dictionary](data-dictionary.md). No new dependency or cloud/database connection is required. The default corpus is versioned; temporary alternate seeds belong in a fresh `qa/` directory. These checks do not prove runtime authorization, a live ticket transaction or LLM quality.

## N06 local business slice

Use the same two development scripts. `scripts/dev-backend.sh` defaults the process to `OPSPILOT_ENV=development` and `OPSPILOT_DEV_IDENTITY=true` only when each variable is absent. It binds 127.0.0.1:8000 with proxy-header trust disabled. Explicit supplied values are preserved; empty/unknown values fail rather than becoming valid defaults. No .env file is automatically loaded.

Direct application startup defaults to production + disabled development identity, with the original health route, unavailable authentication routes and no fixture/model loading. Enabling development identity in staging/production fails startup. The frontend stays on 127.0.0.1:5173 and proxies /api to the local backend. This is a synthetic fixed-identity demonstration, not real authentication.

Try `syn-order-000035`: pending, MYR 1303.07, promised 2026-09-18T17:53:37Z at the fixed fixture cutoff 2026-10-01T00:00:00Z. `syn-order-999999`, `syn-order-000001` and `syn-order-000002` all show unavailable without facts or answer. The latter two are deliberate synthetic ownership denials. Full response/identity/origin/evidence and validation requirements are in [local-slice.md](local-slice.md). The shared checks continue to include meaningful backend/UI tests; actual browser and cold-start observations are separately retained under N06 evidence.

Stop both processes with Ctrl+C after reviewing. The N06 demo does not require authentication configuration. Do not expose the demo on a public interface or infer a production login/model/data layer from its success.

## macOS offloaded dependency recovery

On 2026-10-13, local dependency files had the macOS `dataless` flag: directory entries existed but their contents were not resident. Python stalled in dependency-file reads and Vitest workers timed out before executing tests. An existing environment is not ready merely because its directories or binaries exist. Restore the files before rerunning checks; do not increase test timeouts, skip tests or change pinned packages to hide this condition.

From the project root, inspect representative files without modifying them:

```sh
ls -lO .venv/lib/python3.13/site-packages/pytest/__init__.py frontend/node_modules/vitest/dist/workers/forks.js
```

If `dataless` appears, restore the affected dependency folders in Finder using Download Now; wait for downloads before testing. To reduce recurrence, select Keep Downloaded for the affected folders when available. Relevant project-local folders are `.venv`, `frontend/node_modules`, `qa/python`, `qa/tools` and `qa/tooling`; `qa/uv-cache` and `qa/npm-cache` are disposable package caches rather than source. Do not remove downloads while tooling is running. Do not disable global iCloud synchronization or move the project as a troubleshooting shortcut. See [Apple's folder download guidance](https://support.apple.com/guide/mac-help/work-with-folders-and-files-in-icloud-drive-mchl1a02d711/mac).

After restoring contents, run `bash scripts/check.sh` unchanged. Lint/type errors, failed assertions and audit findings still require their own fixes; absence of the flag alone does not pass checks. Dependency audits need network access. For a real local routing check, start both documented development scripts and run the smoke command above, then stop both services. Interrupted/failed attempts stay in local evidence; only a completed zero-exit run is a pass. These steps restore the local environment, not cloud access or human approval.

## N07 local database addition

The database-model/migration increment is implemented separately from the existing file-backed application. See [database contracts and local lab](migrations.md). `bash scripts/check.sh` now requires a running local Docker engine and executes real PostgreSQL integration tests through `scripts/check-db.sh`; `scripts/db-lab.sh --shell` opens a disposable SQL practice session. Source lives in `backend/app/db/`, frozen revisions in `backend/migrations/`, and database tests in `backend/tests/database/`. The N06 business demo remains file-backed. N08 separately introduces PostgreSQL session access when explicitly configured.

## N08 authentication

Open `http://127.0.0.1:5173/auth` on the existing two-server demo to see the unconfigured sign-in state. Real authentication runs separately through `bash scripts/dev-auth.sh`, with a built frontend, trusted local HTTPS certificate, migrated disposable database and existing Cognito configuration. Follow [authentication.md](authentication.md); never co-enable fixed development identity. Actual Cognito and cloud proof remain separate requirements.

## N09 business authorization

With authentication enabled, the same server now exposes scoped order, policy, committed-ticket, run and event reads. See [access-control.md](access-control.md) for exact routes, role/object predicates, current-role checks and error contracts. These are read guards; they do not launch workflows or create tickets. No migration, new dependency or dedicated business-browsing UI is added. The fixed-identity demo retains its separate contract and does not exercise the authenticated service.

A fresh session may read owned historical run metadata but cannot become the old run's originating session for events, checkpoints or tool reads. Policy SQL filters organization, explicit ACL, region, publication and effective time before its candidate limit. Checkpoint reads stay internal; HTTP events expose bounded metadata only. Future retrieval, worker and write integrations must keep enforcing the documented authorization boundary. Implementation checks and owner acceptance remain separate from this guide.


## Local policy retrieval

Run `bash scripts/retrieval-lab.sh` from the repository root with Docker Desktop running. It creates and cleans up an owned disposable pgvector database, imports 84 synthetic policy paragraphs twice and reports the fixed development query results. No model credentials or shared database are required. This is a command-line rehearsal; authenticated browser integration is not implemented by this increment. See [retrieval](retrieval.md).


The secret gate recognizes three exact public-source checksum pins only after hashing their named local public files. It accepts a single mapped literal assignment, rejects source/path/assignment drift, symlinks and raw or escaped reuse, and classifies only the matching hexadecimal finding at that line. All other detectors and findings remain active. Malformed mapped code fails with a sanitized error; source snippets are not printed. Fault tests cover these boundaries.

## Authorized browser workbench

The policy-retrieval command-line baseline now has a separate authenticated `/workbench` journey. Run `bash scripts/workbench-lab.sh` for a newly owned PostgreSQL/HTTPS rehearsal with an explicitly synthetic local sign-in, or use the configured real-authentication server for its normal `/auth` and `/workbench` pages. Follow [workbench](workbench.md) for exact URLs, certificate handling, inputs, shutdown and limitations. This is not a live-provider or generated-answer proof.

`bash scripts/test-browser.sh auth-signin.spec.ts workbench-real.spec.ts workbench-ui-faults.spec.ts` runs the separately installed pinned Chromium browser and the original authentication/evidence checks. It is a local browser check in addition to `scripts/check.sh`; no remote CI result is inferred. Keep reports and screenshots local.

## Frozen business regression profile

Run `bash scripts/check-sprint1.sh` for the twelve first-workflow risk groups and an isolated ownership-defect detection proof. It reuses real PostgreSQL and browser cases with fixed selectors, separate intercepted UI cases, strict result accounting and fresh ignored output for each invocation. See [Sprint 1 regressions](sprint1-regressions.md) for prerequisites, scope, artifacts, cleanup and failure handling. No new product service, dependency or database migration is introduced. This does not replace `scripts/check.sh`, real-provider proof or human decisions.

This workspace also contains a generated `frontend/node_modules 2` dependency copy with offloaded files. It is preserved but excluded from publication, lint, test discovery and the owner-local kit scan/copy, just like the active generated dependency directory. All application test selections stay enabled; do not treat third-party tests in an unused duplicate as project tests. Restore the actual locked runtime if it is offloaded; this exclusion does not replace that repair.


## Local trained semantic retrieval

After normal locked setup, run `bash scripts/setup-semantic-model.sh` to acquire
and verify the fixed small model assets, then `bash scripts/hybrid-retrieval-lab.sh`
with Docker Desktop running. Inference itself is offline and the comparison owns
and removes its database. The browser remains on its existing lexical contract.
Read [retrieval](retrieval.md) for precise startup/output, reproducibility, bounds
and the distinction between development recall and generated-answer quality.

## N14 authenticated answers

See [delivery explanations](answers.md) for the separately versioned answer API, deterministic rule and citation boundary, controlled LangChain adapter, local browser rehearsal and remaining live-provider proof. Existing evidence and startup-demo routes remain unchanged.

## Durable local workflow

N15 adds a real LangGraph node-boundary worker, PostgreSQL queue/leases/checkpoints, safe status/events and an owned process-kill/recovery rehearsal. See [durable workflow runbook](agent-workflows.md). The existing workbench remains unchanged; N15 queue admission is a separate authenticated API. No confirmed ticket action or live model call is enabled.


### Confirmed local mock-ticket workflow

Use `bash scripts/workbench-lab.sh --worker --port 9643` to start an owned HTTPS database-backed workbench and a separate local durable worker. The default lab remains API-only. No worker or database survives normal lab shutdown. Follow [the workbench runbook](workbench.md) and [mock-ticket contract](mock-tickets.md); this enables synthetic local effects only. The separate [MCP adapter](mcp-tools.md) exposes a read-only authorized lookup and is disabled in production.


## N17 local operational analysis

N17 (development unit 17) provides a separate read-only browser journey. From the project root, with locked dependencies installed and Docker running, execute `bash scripts/analytics-lab.sh`. It creates an owned disposable database and restricted aggregate LOGIN and defaults to analyst identity at `https://127.0.0.1:9743/analytics`. Wait for the terminal readiness messages, open the account page, click its **Sign in** once, then choose **Open operational analysis**. The complete [analytics walkthrough](analytics.md) explains every field and expected result.

The default fresh analyst comparison is 111/114 delayed/eligible orders versus 194/206, or −3.193664 percentage points. The fixed cutoff and current scoped-data fingerprint are shown alongside the numbers. This is synthetic historical analysis with methodology-only citations and no causal claim. No model or worker is started by this command. Ctrl+C cleans up this lab's database login, certificate and database; investigate any cleanup warning. Use a different explicit port if an earlier lab occupies 9743; no existing server is reused or replaced.


## Release preparation checks

Use `bash scripts/check-release.sh` for the local release evidence and workflow contracts, and `uv run --locked python -m scripts.setup_container_tools` for checksum-pinned macOS ARM/Linux AMD64 Helm and scanner tools. The full local `scripts/check.sh` retains application, database, frontend, secret and dependency checks. Prepared CI additionally runs actual amd64 image scans and isolated infrastructure mock plans/configuration scans, with all required outcomes aggregated without deployment credentials. See [release boundaries](release.md); CI configuration and local results do not prove remote enforcement or authorize publication.


## N23 local observability rehearsal

Run `bash scripts/observability-lab.sh --output qa/n23-observability-owner-01` from the project root with Docker running. Use a fresh output directory each time. Wait for `Local observability rehearsal ready.`, then open `https://127.0.0.1:10043/__lab/observability`. The loopback HTTPS certificate is temporary and self-signed. This separate explicit lab uses synthetic identity and model responses and an owned disposable database; normal application startup does not register its fault routes. Control+C stops it and records redacted evidence in the chosen local directory. Do not reuse a previous output path or expose this lab publicly.

The automated actual-browser rehearsal is `npm --prefix frontend run test:e2e -- --config playwright.observability.config.ts` after sourcing `scripts/env.sh` and selecting the installed Playwright browser directory as described in the [operations guide](operations.md). The configuration starts and cleans up its own lab. The [incident runbook](runbooks/incident.md) explains actual local alert receipts, explicit recovery and outstanding CloudWatch deployment. Traces are bounded, expire from memory after 900 seconds when accessed or appended, and exclude question/error contents. Saved local evidence is retained until explicitly removed by its owner; memory expiration does not delete those files. A billing field of `null` means unmeasured, not zero.
