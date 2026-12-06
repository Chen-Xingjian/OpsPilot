# Sprint 1 business regressions

Sprint 1 is the first database-backed, authenticated order/evidence increment. Its regression profile reuses existing tests, grouped by twelve business risks in `backend/tests/workflows/sprint1_matrix.json`. A group is a business scenario, not an additional test or a coverage percentage. The matrix fixes setup, independently expected outcomes, exact test selectors and limitations before execution.

## Run

From the project root, with Docker Desktop running and the locked project environment installed:

```sh
bash scripts/check-sprint1.sh
```

The separately installed pinned Chromium browser must be available under `qa/playwright-browsers`. If absent, use the browser-install steps in [workbench](workbench.md). Ports 8443 and 8444 must be free. This command owns temporary PostgreSQL containers and loopback HTTPS browser servers; it accepts no shared database connection. It does not require cloud/model credentials and does not install global trust.

Every invocation writes to a fresh directory under ignored `qa/n12-regression/`. Keep its candidate/configuration manifest, exact test results, logs and summary together. Missing, extra, skipped, failed or retried required tests cannot count as success. Retain a failed directory, diagnose its cause, and rerun only after a documented repair or restoration of a missing prerequisite. Never edit expected outcomes to match a failure.

The profile covers owned orders and source citations; region/version boundaries; foreign/missing orders; role and session changes; policy scope; unknown or unavailable evidence; actual database lock timeout; browser deadline/cancel/deduplication; inert source content and malformed results. Real-backend browser journeys and intercepted-response browser faults are identified separately. The latter exercise the rendered interface, not the server's corresponding failure mechanism.

The runner also verifies an existing ownership-denial test against an isolated temporary application copy with precisely one owner predicate removed. The required sequence is original pass, intended authorization assertion failure, original pass. Import/collection/database errors do not establish defect detection. The real workspace source and test assertions stay unchanged; the mutant is never publicly served. Expected mutant failure is recorded separately from a failing product check.

## Evidence boundaries and cleanup

Keep source/configuration digests and selection metadata with results. Browser screenshots go to invocation-specific ignored output, never historical node evidence. The profile is a bounded local regression check, supplementary to `bash scripts/check.sh`; it does not replace full affected checks, genuine human technical review or owner acceptance. It is not a remote CI result.

The existing local lab uses an explicitly synthetic identity provider. It exercises actual local sessions, authorization and PostgreSQL, but cannot prove real Cognito login. Current responses contain original evidence and `generation_status=not_run`: no live model answer or semantic-retrieval uplift is measured. Public development fixtures are used; sealed evaluation inputs are excluded. Keyboard and narrow-viewport checks do not establish full accessibility conformance or multi-browser behavior.

The command should finish and clean up its owned resources automatically. Keep the terminal open until it exits. On interruption or a cleanup warning, retain the output and investigate the exact owned resources; never use a blanket Docker prune or remove unrelated containers. If Docker is unavailable, ports are occupied, or dependency files are offloaded, fix that prerequisite first. See [development](DEVELOPMENT.md) for offloaded-file diagnosis and [workbench](workbench.md) for a manually operated page.

Human review, owner observations, weekly review decisions, learning attempts and capacity forecasts belong in separate owner-local records. Automated execution supplies none of those decisions.
