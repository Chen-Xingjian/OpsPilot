# Planned repository layout

This is the canonical layout for application scaffolding and future node artifacts. N03 has materialized the minimal backend/app API, backend/tests, frontend/src, lockfiles and local/CI scripts. N04 has also materialized `infra/proof/{terraform,charts,fixtures}` and its local validation entrypoint. N05 has materialized synthetic generation/validation, `data/policies`, the versioned fixture output `data/processed/n05` and `tests/{data,fixtures/n05}`. N06 adds the development-only order-facts slice in `backend/app/{orders,answers}` and `frontend/src/features/orders`, with scoped backend and UI tests. N07–N09 additions are detailed below. Other directories remain future targets; appearance in this layout is not implementation evidence. Keep node IDs, acceptance criteria and live status in `BACKLOG.json`. Apply SQE_PLAN (owner-local material) and GITHUB_QUALITY (owner-local material).

```text
.agents/skills/opspilot-project/
.github/{workflows,ISSUE_TEMPLATE}/
backend/
  app/{api,auth,authz,db,orders,policies,retrieval,answers,agent,tools,tickets,analytics,observability,worker}/
  app/agent/{prompts,checkpoints}/
  tests/{unit,integration,security,workflows,tools}/
  migrations/
  Dockerfile
frontend/
  src/{features,components,api}/
  src/features/{auth,orders,analytics,review}/
  Dockerfile
data/{raw,processed,schemas,manifests,policies}/
evals/{dev,validation,retrieval,reports}/
infra/{terraform,helm,gitops,proof}/
tests/{kit,e2e,performance,smoke}/
scripts/
docs/{adr,runbooks,evidence,quality}/
docs/reports/{zh-CN,nodes}/
release/
compose.yaml
pyproject.toml
uv.lock
frontend/package-lock.json
```

## Conventions

- Use `backend/app` for Python application modules and `backend/tests` for backend behavior tests. Cross-system browser, deployment, and performance checks belong under root `tests`.
- Keep API and worker in the same backend image with distinct entrypoints. Agent prompts and checkpoints belong within the `agent` module; persistence also uses the shared database layer.
- Use `frontend/src` for UI code. Feature folders describe business journeys rather than cloud or model internals.
- Use `evals` consistently, with `validation` as the validation split directory. Sealed items and gold labels must remain in a genuinely isolated evaluator boundary, outside the ordinary agent-readable repository. Renaming a directory does not establish that isolation.
- Use `infra/terraform` for infrastructure, `infra/helm` for the application chart, `infra/gitops` for environment release references, and `infra/proof` for startup compatibility experiments.
- Proof resources need a separate, explicit ownership/state and teardown boundary. Do not import temporary proof resources into permanent Terraform stacks implicitly or let two states manage the same object.
- Put actual node check outputs under `docs/evidence/Nxx/`, using English summaries and safe redaction. Chinese project or node narratives and bilingual briefs belong in the language policy's report paths.
- Release manifests reference actual commits, image digests, model/data/scoring versions, and evidence. Planned files must not be represented as generated results.
- Startup uses `uv` and the Node/npm lockfile shown above unless a documented compatibility decision changes the package manager. Record executable commands and supported versions only after they have been verified.

`BACKLOG.json` lists concrete planned artifacts using these conventions. At startup, create only the files needed for the selected node. If an actual implementation requires a different layout, update this file, the backlog's artifact paths, README, workflows, and relevant report references together; do not maintain parallel directories for the same responsibility.

Engineering text follows LANGUAGE_POLICY (owner-local material). This layout changes planned path spelling only; it does not authorize cloud resources, publishing, or execution of later nodes.

## Prospective integration placement, 2026-10-13

Follow [ADR-0004](adr/0004-ai-integration-boundaries.md): bounded LangChain components belong in `backend/app/answers`; the local-only read-only MCP adapter belongs in `backend/app/tools/mcp`; main orchestration stays in `agent`, durable execution in `worker`, and redacted tracing in `observability`. Add these paths only in their scheduled nodes. Keep frontend live-contract parsing with its business API/feature, distinct from the fixed local demo contract. Development questions and annotations use `evals/dev`; frozen source fixtures stay unchanged. Optional role-practice environments are isolated owner-local work under ignored `qa/learning`, with separate dependency/evidence records and no production imports. This reserves placement, not completed code or a new service.

## N07 local database addition

The database-model/migration increment is implemented separately from the existing file-backed application. See [database contracts and local lab](migrations.md). `bash scripts/check.sh` now requires a running local Docker engine and executes real PostgreSQL integration tests through `scripts/check-db.sh`; `scripts/db-lab.sh --shell` opens a disposable SQL practice session. Source lives in `backend/app/db/`, frozen revisions in `backend/migrations/`, and database tests in `backend/tests/database/`. No application runtime database switch occurs.

## N08 authentication addition

`backend/app/auth/{config,provider,store,routes,server}.py`, `frontend/src/features/auth/`, additive migration `0004_auth_sessions.py` and focused unit/database tests implement the optional Cognito adapter and shared sessions. `scripts/dev-auth.sh` serves the built `/auth` page over same-origin HTTPS. `docs/authentication.md` is the canonical runbook; owner-local bilingual handoff remains under `docs/reports/nodes/N08.md`. Real Cognito proof remains separate; the following increment adds business read authorization.

## N09 authorization addition

`backend/app/authz/{policy,service,routes}.py` implements the role allowlists, transaction-scoped object guards and authenticated HTTP reads, reusing `SessionStore.identity()` in `backend/app/auth/store.py`. Database and HTTP-on-database cases live in `backend/tests/database/test_authorization.py` and `test_authorization_routes.py`; the structural security contract is in `backend/tests/security/test_authorization_contract.py`. No new schema revision, dependency, service or frontend feature directory is required. The public engineering contract is [access-control.md](access-control.md); its owner-local companion is `docs/reports/zh-CN/ACCESS_CONTROL.md`. Later retrieval/worker/tool modules must call these guards and implement their own additional execution controls; their planned directories do not mean those integrations already exist.


Policy retrieval lives in `backend/app/retrieval/`, with additive migration `0005_policy_retrieval`, public development labels under `data/retrieval/`, and the one-command disposable rehearsal `scripts/retrieval-lab.sh`. Technical contracts are in `docs/retrieval.md`; owner reports/evidence remain local under the existing publication policy.

## Authorized browser integration

`frontend/src/features/workbench/` owns typed evidence requests, state transitions and citation presentation. `backend/app/retrieval/service.py` composes an authorized order/evidence read; `backend/app/authz/routes.py` exposes it. Shared static page serving is in `backend/app/auth/pages.py`; the CLI-only synthetic provider and owned HTTPS rehearsal are in `backend/app/auth/workbench_lab.py` with `scripts/workbench-lab.sh`. Browser checks live under `tests/e2e/`, configured by `frontend/playwright.config.ts` and run with `scripts/test-browser.sh`. These are local test facilities, not a second backend service or deployed identity provider. See [workbench](workbench.md).

## First-workflow regression profile

`backend/tests/workflows/sprint1_matrix.json` binds twelve business risk groups to existing database and browser tests. `scripts/check-sprint1.sh` and `scripts/sprint1_regression.py` execute the frozen profile and isolated defect proof; harness contract tests live in `tests/tooling/test_sprint1_regression.py`. Each run owns fresh ignored output under `qa/n12-regression/`. The technical runbook is [Sprint 1 regressions](sprint1-regressions.md); bilingual handoff and quality records remain owner-local. This adds verification tooling, not a new application module or service.


## Semantic comparison increment

N13 adds `backend/app/retrieval/{semantic,ranking,hybrid,hybrid_lab}.py`, additive
migration `0006_semantic_retrieval.py`, focused unit/database tests and the frozen
public comparison protocol under `evals/retrieval/`. The source/model pin is
`data/retrieval/n13-model.json`; downloaded model assets remain ignored under
`qa/models/n13`. Use `scripts/setup-semantic-model.sh` for explicit asset setup and
`scripts/hybrid-retrieval-lab.sh` for a fresh owned database comparison. Technical
instructions are in [retrieval](retrieval.md); private reports/evidence remain local.

## N14 answer increment

- `backend/app/answers/contracts.py`, `rules.py`, `service.py`, `routes.py`: authenticated answer-v1, verified policy rules, reauthorization and bodyless CSRF-protected requests.
- `backend/app/answers/generation.py`, `bedrock_worker.py`: explicitly activated isolated LangChain candidate adapter; no default live invocation.
- `backend/app/answers/lab.py`, `evals/answers/`, `scripts/answer-lab.sh`: public template-only comparison and truthful absent live-model row.
- `frontend/src/features/workbench/answer-api.ts`, `AnswerCard.tsx`: separate strict browser contract and plain-text decision presentation.
- `frontend/playwright.answers.config.ts`, `tests/e2e/answers-real.spec.ts`: independent-port real local browser verification.
- `docs/answers.md`: runtime contract, limits, local reproduction and pending live/human evidence.

## N15 local durable execution

`backend/app/agent/` contains fixed graph/runtime-skill contracts, fenced PostgreSQL persistence, mutation routes and an owned recovery lab. `backend/app/worker/` supplies the separate Python process entrypoint. `backend/migrations/versions/0007_durable_agent.py` adds runtime storage. `backend/Dockerfile` and root `.dockerignore` define one restricted, non-root backend image for API/worker commands. `scripts/agent-lab.sh` runs the owned six-scenario process rehearsal; real database tests and report-layer unit checks preserve distinct evidence scopes.


### N16 confirmed mock actions and read-only protocol adapter

`backend/app/tickets/` owns durable proposal, approval, atomic simulated action and local fault rehearsal code. `backend/app/tools/mcp/` adapts one existing authorized lookup to isolated local stdio transport. Neither creates a new application backend or an external write integration. Real database and protocol regressions belong in `backend/tests/database/`; the confirmation browser journey belongs in `tests/e2e/`. Technical contracts are in `docs/mock-tickets.md` and `docs/mcp-tools.md`; owner review/evidence remain local.


## N17 aggregate analysis

N17 (development unit 17) materializes `backend/app/analytics/{contracts,service,routes,local,lab}.py`, the additive `backend/migrations/versions/0009_operational_metrics.py`, and `frontend/src/features/analytics/`. The existing static server serves `/analytics`; the existing account and workbench pages link to it. `scripts/analytics-lab.sh` owns the analyst browser rehearsal and `scripts/analytics-proof.sh` owns a disposable privilege/metric rehearsal. Database boundary and independent metric-oracle tests stay under `backend/tests/database/`; browser integration stays under `tests/e2e/`. The public technical contract is [analytics](analytics.md). No new backend service, worker or model adapter is introduced.

## N18-N19 evaluation and security verification

`evals/contracts.py`, `dataset.py`, `scoring.py`, `runtime.py` and `runner.py` implement public evaluation preparation; `dev/tasks.json`, `manifest.json` and `calibration-plan.json` preserve the seen development inventory and unlabelled preparation. Validation and sealed material are not populated by these tools. `scripts/evaluation-lab.sh` runs the public rehearsal.

`backend/app/security/audit.py` owns fixed redacted rejection classifications; `backend/app/tools/mcp/client.py` bounds trusted-child stderr forwarding. Security verification lives in `backend/tests/security/n19_matrix.json`, the corresponding security/database tests, and `tests/e2e/security-real.spec.ts`. `scripts/security-lab.sh` runs `scripts/security_regression.py`, reusing bounded command/report helpers from `scripts/sprint1_regression.py`. Private run outputs stay in `qa/` and curated evidence remains owner-local. The technical contracts are [evaluation](eval-protocol.md) and [security regressions](security-regressions.md).


## Local container rehearsal

- `backend/app/container/`: explicit owned-container configuration, bootstrap, API/worker entrypoints and meaningful probes.
- `frontend/Dockerfile` and `frontend/nginx.conf`: locked web build and non-root static serving.
- `infra/helm/opspilot/` and `compose.yaml`: local service/resources/secret-reference configuration; optional cloud ingress remains render-only.
- `scripts/container_gateway.py` and `scripts/container_rehearsal.py`: bounded loopback TLS routing and one explicitly owned kind rehearsal.
- `docs/containers.md`: reproducible commands, boundaries and proof limitations.

## N21 infrastructure preparation

`infra/state-bootstrap` owns the separate protected state bucket/key plan; `infra/terraform` owns the main Singapore network/data/identity source and mock plan tests. `infra/terraform/bootstrap` holds unexecuted bounded Auto Mode/ALB templates; it is not a live Kubernetes deployment. `scripts/{setup_cloud_tools.py,cloud_preflight.py,cloud-plan-check.sh}` provide project-local tool installation and credential-isolated schema/mock checks. See [cloud infrastructure](cloud-infrastructure.md). Existing N04 proof state and N20 local-only runtime stay distinct; reports and raw evidence remain owner-local.


## N22 cloud composition and release preparation

`backend/app/cloud/` composes existing authentication, analytics and durable-worker services with validated Singapore targets, scoped rotating credentials and verified database TLS. `infra/helm/opspilot-cloud/` and `infra/gitops/` prepare separate cloud workload/control manifests without modifying local lab guards. `scripts/release_build.py` produces actual amd64 local images, raw scans, software inventory and self-authored receipts; `scripts/release_gate.py` rejects mismatches/stale inputs and unresolved findings. The expanded read-only CI checks include required failure propagation and Linux tool support. See [cloud runtime](cloud-runtime.md), [cloud deployment](cloud-deployment.md), [release boundaries](release.md) and [dependency updates](runbooks/dependency-update.md). Real ECR publishing, verified remote approvals and protected promotion remain incomplete; private handoff/evidence stay local.


## N23 application and browser observability

- `backend/app/observability/`: isolated OpenTelemetry provider, strict record schema, HTTP/browser receipt boundary, local alert monitor and measured-usage ledger. `lab.py` is an explicit loopback rehearsal entry point, excluded from normal startup.
- `frontend/src/observability/`: fixed-code error capture, validated request receipts, bounded fail-isolated delivery and accessible render recovery.
- `scripts/observability-lab.sh`, `frontend/playwright.observability.config.ts`, `tests/e2e/observability*-real.spec.ts`: owned local database/certificate/process lifecycle and real-browser fault/alert/recovery/worker checks.
- `backend/tests/observability/` and `backend/tests/database/test_observability.py`: focused contracts and actual database integration checks.
- `docs/operations.md`, `docs/runbooks/incident.md`: published engineering behavior and incident boundaries. Owner cards, Chinese reading counterparts and evidence remain local under ignored `docs/reports/` and `docs/evidence/N23/`.

No external trace exporter, remote notification receiver or fault-injection production route is enabled by this addition. Existing frozen evaluation artifacts remain the evaluation baseline; N23 fault records have their own revision and run directory.


## N24 cloud candidate preparation

`backend/app/cloud/generation.py` and `model_worker.py` provide the explicit cloud-only bounded model path; the local adapter keeps its original credential boundary. Cloud composition binds optional memory-only diagnostics to a declared source commit. `infra/helm/opspilot-cloud/` carries disabled-by-default model and diagnostics configuration; actual IAM/model destinations and telemetry delivery still need live target proof.

`scripts/cloud_candidate.py`, `scripts/check-cloud-candidate.sh` and `tests/tooling/test_cloud_candidate.py` prepare ten business-case evidence checks without contacting any cloud target. Their local consistency result is separate from actual execution, authenticity, human review and promotion. See [the cloud candidate protocol](cloud-candidate.md). N24 owner cards/Chinese reading and raw evidence stay local under ignored report/evidence paths. The analytics workflow remains deterministic.


## N25 development quality analysis

`evals/analysis.py` freezes and checks permitted development-run comparisons; `evals/calibration.py` prepares original-response review packets and validates supplied calibration bindings without authenticating a human. `scripts/quality-analysis.sh` is the locked local entry point; focused adversarial and arithmetic tests live in `tests/data/test_n25_*.py`. The existing public runner includes the SQL assets executed by database migrations in its source fingerprint.

The canonical contract is [quality analysis](evaluation.md). Generated analyses, response-review packets and human labels remain private under `qa/`, ignored `evals/reports/`, and `docs/evidence/N25/`; no sealed material is created or read. Bilingual owner cards remain under ignored `docs/reports/`.


## Local performance and cost measurement

The performance helpers live in `backend/app/performance`, with cross-system measurement/accounting checks in `tests/performance`. `scripts/performance-lab.sh` runs only an owned local database and loopback application/worker workload. `docs/performance-cost.md` defines the workload, percentile/cost denominators and local versus cloud limitations. Private raw outputs remain under ignored `qa` and local node evidence paths. The regular local/CI check includes performance-helper tests; the bounded actual workload is an explicit local command, not a paid-model load test.


## Local rollback and migration compatibility

`scripts/rollback-lab.sh` and `scripts/rollback_rehearsal.py` extend the existing owned local container rehearsal through an optional completion hook. The dedicated proof uses a disposable local Git desired-state repository and explicit Helm reconciliation; it does not mutate the user's Git history or deploy to cloud. `backend/app/db/rollback_proof.py` verifies existing additive migration compatibility and serialized once-only execution in a separate owned PostgreSQL database. Meaningful tests live in `tests/tooling/test_n27_rollback.py` and `backend/tests/database/test_n27_migration_compatibility.py`. `docs/runbooks/rollback.md` distinguishes local rehearsal from approved cloud rollback and separate database restoration. No new production schema revision is added.

## N28 isolated restore addition

`backend/app/db/{restore_lab,restore_workload}.py` and `scripts/restore-lab.sh` own a synthetic logical-backup/isolated-restore and persisted-confirmed-task rehearsal. The existing disposable database helper retains its default contract and adds bounded N28 purpose labels. `tests/tooling/test_n28_restore.py` and `backend/tests/database/test_n28_restore_workload.py` cover lifecycle safeguards and real data/business oracles. The canonical procedure is [isolated restore](runbooks/restore.md); owner reports/evidence remain local. No production schema revision, arbitrary database target, cloud restore or new application service is introduced.


## N30 candidate preparation

`release/acceptance-criteria.json` defines technical release criteria. `scripts/rc_manifest.py` prepares and verifies `release/rc-manifest.json`, a proposed content inventory, never an approved freeze or release. Tests belong in `tests/tooling/test_rc_manifest.py`; the existing check entrypoint covers the new helper. Source, model/prompt/retrieval/scorer inputs and public criteria are bound without reading sealed content. Private node/audit/human records remain in ignored `docs/evidence/N30/` and `docs/reports/`. The public proposal contains no owner decisions, private reports or secrets.


## N32 aggregate preparation

`evals/aggregate_review.py` validates only sanitized aggregate structure/arithmetic and offers a pure synthetic `--demo`; `tests/data/test_n32_aggregate_review.py` exercises count, binding, uncertainty, privacy and false-approval boundaries. It has no file-import CLI, sealed loader, model/network call or execution adapter. The source publication allowlist adds only this exact module path.
