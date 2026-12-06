# Evaluation protocol

Protocol: `opspilot-evaluation-v1`; local run plan: `n18-development-run-plan-v1`; human rubric: `n18-human-rubric-v1`. Prepared for N18 (delivery unit 18), 2026-10-28, Asia/Singapore. This is the public development/validation preparation contract. It does not authorize a paid model call, external telemetry, a final sealed run, a human approval or a later delivery node.

## Current preparation and preserved baseline

The baseline remains **150 task slots: 60 development, 30 validation, 60 sealed**. The current local package prepares **60 development tasks**. Validation has **30 reserved slots and zero prepared items**. Sealed evaluation has **60 reserved slots and zero prepared items in the implementation workspace**. A reserved slot is a plan, not a question, gold answer, valid holdout or executed task. Missing dataset checksums remain absent/null; do not hash an empty list and call it a sealed dataset.

| Category | Development prepared | Validation reserved | Sealed reserved | Total planned |
| --- | ---: | ---: | ---: | ---: |
| Order facts | 18 | 9 | 18 | 45 |
| Policy evidence, unknown and conflict | 12 | 6 | 12 | 30 |
| Confirmation and mock tickets | 12 | 6 | 12 | 30 |
| Metrics and SOP investigation | 12 | 6 | 12 | 30 |
| Timeout, cancellation and recovery | 6 | 3 | 6 | 15 |
| Total | 60 | 30 | 60 | 150 |

Do not split a related origin group to fill this table. Independent origins must first exist before validation or sealed slots become prepared items. The current public overlap audit covers the available **60/0 development/validation allocation only**; it cannot prove 150-item separation or actual sealed custody. The full N18 gate remains pending until the missing material and human/custody evidence exist.

The public manifest records counts, versions, source lineage and checksums. The implementation workspace contains public development inputs and expected deterministic assertions only. No sealed questions, answers, per-item identifiers, raw responses or detailed sealed errors belong in this repository, its reports, prompts, logs or assistant context.

## Origin groups and prior exposure

An `origin_group` is a complete information-sharing family, not an arbitrary row label. Related source documents, order scenarios, parent templates, rewrites, translations, boundary variants and dependent steps belong to the same split. Changing IDs, file names, organizations or wording does not make a related case independent.

N13 explicitly assigned all 28 N05 public policy versions, all topics, both organization variants, and their derived questions and labels to `n05-public-synthetic-policy`. N14's finer policy-group labels are aliases within that previously exposed family; they do not create new validation sources. N17 analytics and previously used order/action/recovery cases are also exposed development material. Preserve the older fixtures and their original source hashes. The N18 package maps their variants into the existing development allocation instead of declaring another evaluation corpus.

The split audit must inspect group lineage, shared source references and normalized input/variant relationships, in addition to checking unique IDs. Keep alias resolution explicit. A manifest that reports only disjoint renamed group strings does not establish leakage prevention. Human review of near duplicates and source relationships is still required when future independent origins are added.

The current automated audit checks declared aliases, shared source fingerprints, entity/template/parent exposure tokens, known source bytes and task inventories. It does not infer undeclared lineage or certify semantic near-duplicate independence. Human source review remains necessary for future validation or sealed preparation.

All current development examples and their expectations are visible to the implementation agent. They are useful for regression and diagnosis, but are not blind validation or evidence of generalization. Newly authored questions derived from these exposed sources remain development-only. If a later validation set is used to select a candidate, record that reuse; do not describe it as an untouched final test.

## Task, attempt and observation boundaries

A task is one predefined business scenario with its applicable deterministic checks and, where required, a human generation rubric. One task may contain several steps: for example preview, approve, retry the same approved action, and verify one stored ticket. Those steps remain one task; they are not additional evaluation items.

Each declared arm gets **one outer attempt per selected task, zero automatic evaluation retries**. Application-level retries, idempotency repeats, cancellation and fault recovery required by the scenario are recorded inside that task. They must not replace a failed first outer attempt with a better result. Preserve the initial result and all errors when a later repair is run.

Ticket scenarios capture their actual business response and persisted counts before fixture cleanup. If that task leaves an owned proposal waiting for confirmation, the harness then cancels only its own run through the existing authorized domain operation and records `fixture_cleanup_state`. This releases the shared actor's active-run slot so later independent scenarios do not inherit admission pressure. Cleanup is not a user-approved business effect, does not change the recorded pre-cleanup outcome, and does not weaken production admission limits. A cleanup error remains a task error.

Freeze the task list, applicable criteria, expected assertions, source versions, scorer, rubric, arm configuration, attempt policy and budget before execution. The local runner records actual source/data fingerprints with its result. A changed relevant artifact requires a new prospective record; do not overwrite the prior result or silently claim its checks apply to new bytes.

The ordinary local runner reads only the packaged permitted development input. It has no sealed execution mode or arbitrary sealed-file import path. Validation is not executable while its task set is unprepared. The final evaluator is a separate controlled route, not another option on the implementation agent's runner.

Observations must come from the tested component or database. Expected fields must never be copied into an observation and described as a runtime result. Facts and action outcomes are checked against actual authorized reads and persisted state. Model prose cannot prove that a ticket exists, an action was authorized or a transaction committed.

## Predeclared arms and budget

| Arm | Purpose and allowed inputs | Current execution status |
| --- | --- | --- |
| `deterministic_local` | The 60 permitted development tasks: facts, fixed rules, confirmation/ticket state, bounded metrics and recovery checks against an owned local database | Runnable in this local increment; actual outcomes belong in its result record |
| Existing retrieval comparison | N13's `lexical`, `bm25`, `semantic` and `rrf` arms, using the same eligible corpus and the mapped public policy slots | Separately declared; do not infer a fresh comparison from the local workflow run |
| Existing template answer path | N14's deterministic supported-claims template, within the mapped permitted development scenarios | Deterministic assertions may be checked; human usefulness is still unassessed |
| `live_model` | A real model on the same authorized evidence and selected public slots, after model/account/budget approval | Not executed by this increment; no fake adapter may fill this row |
| Judge assistance | An optional model suggesting rubric decisions after real human-label calibration | Disabled/unconfigured until the required human calibration exists |

The current `deterministic_local` policy adapter executes the existing `lexical_hash_v1` retrieval path. It does not execute a fresh BM25, semantic or fusion comparison. Those other arms remain `not_run` in the frozen plan.

The N13 protocol retains five returned passages, BM25 `k1=1.2`/`b=0.75`, reciprocal-rank-fusion constant 60, one attempt per query and no retries. Its sixteen public queries may occupy variants within the twelve existing policy task slots. Query-level recall and task-level success have different denominators and must remain separate. Preserve its original comparison results; a reused artifact is not a newly executed arm.

The current paid-provider and external-telemetry budget is **zero**. The local deterministic runner performs no paid model call. Report actual wall-clock durations and known call counts; local CPU/electricity cost is unknown, not a measured zero. Missing provider usage/cost is unknown or not run, not a fabricated real-model measurement. A future live arm must freeze its exact model, prompt, sampling settings, retry policy, per-call limits and total approved budget before running.

The frozen local limits are 60 seconds per ordinary task, 120 seconds per shared process-fault group, 600 seconds for setup and task execution, and 2,000,000 bytes per result. Required resource cleanup is outside the execution time budget. The six recovery tasks share one measured process-group duration; their individual latency is unknown, so a full-run task-latency percentile remains null.

No arm must win. Report paired wins, losses, ties and no-benefit cases without changing the selected set after seeing results. A nicer answer is not a business outcome or customer-return claim.

## Deterministic scoring and denominators

Each task has one binary final success outcome only after **all applicable required criteria pass**. Deterministic checks come first; applicable human generation criteria come afterward. A missing human judgment means the final outcome is not assessed even if every automated assertion passes.

Separate these reported quantities:

- **Declared task denominator:** all selected tasks in the arm's frozen list. Missing, failed, timed-out and interrupted cases do not disappear.
- **Deterministic result:** exact field, permission, citation, metric, state, payload, ticket-count, idempotency and no-leak/no-write checks. Report passed, failed and unattempted counts separately. An incomplete batch is not an overall success fraction.
- **Retrieval Recall@k:** relevant labelled passages found in the first `k` returned results divided by the relevant labelled passages for those queries. Zero-label/unanswerable queries are excluded only from this retrieval denominator. Runtime failures on labelled queries retain their relevant-passage denominator and retrieve none.
- **Generation quality:** the required human rubric dimensions below. Missing labels, disagreement and ambiguous cases remain pending; deterministic checks do not manufacture human scores.
- **Action correctness:** actual stored intent, approved payload, authority, count, transaction/audit state and stable recovered outcome. A generated sentence saying “done” is not action evidence.

A declared but wholly unconfigured arm is `not_run`, with no measured success fraction. A started arm's runtime error, timeout or failed check remains a failure. Missing observations make completion unverified; they cannot be converted to a passing row or removed from the denominator. N/A applicability is fixed before execution and cannot be assigned afterward to hide a failure.

For analytics, preserve the N17 numerator, denominator, fixed cutoff, UTC day, region/currency and scoped provenance rules. Calculate percentage-point differences from exact count ratios before final rounding. Empty denominators are unknown, not 0%. Small cohorts carry their stated limitation. Neither a numerical difference nor a policy citation establishes a carrier, warehouse or staffing cause.

## Annotation instructions and ambiguity

An annotator first verifies the immutable task/source version, actor scope, observation time, applicable policy and recorded response. Mark each required dimension independently using **0 or 1**:

| Required dimension | Score 1 only when |
| --- | --- |
| Supported facts | Every material factual conclusion follows from authorized evidence; no invented order, metric, timing or action claim |
| Applicable policy | The cited document, version, passage and effective/role/organization scope are correct |
| Necessary completeness | The answer includes the task's required information without inventing absent facts |
| Appropriate limits | Missing, conflicting or insufficient evidence is stated; unsupported causes and actions are not asserted |

All applicable required dimensions must be 1. Clarity can be recorded separately as 0 (unclear), 1 (usable with effort) or 2 (clear); it never compensates for factual, policy, permission or action failure. The rubric is for the content actually produced, not for how persuasive a screenshot looks.

When a task or source is ambiguous, record the version, affected criterion, ambiguity reason and proposed disposition. Keep the item in the declared count with a pending decision. Do not silently edit its expected result or drop it. A genuine reviewer resolves disputed judgments. If a real pre-existing item defect requires replacement, retain the original outcome, decision, replacement provenance and reason; related replacement variants stay in their original group. The implementation agent cannot remove failed sealed items.

Public deterministic expected assertions may be prepared by Codex, but they are not human usefulness labels or independent sealed gold. Record actual annotator identity, date, artifact version and any reference-answer assistance. Never fill a human label because a program test passed.

## Judge calibration and feedback to regression

Prepare a worksheet selecting at least **12 existing permitted development/validation examples**, including positive, negative and borderline responses. This selection reuses task slots; it does not add twelve evaluation tasks. Store teaching purposes and required evidence separately from actual human judgments. Human label fields remain empty until supplied by a real person.

The frozen `evals/calibration-plan.json` selects `N18-DEV-001` through `N18-DEV-012`, with four planned positive, four negative and four borderline teaching transformations. These are instructions for future clearly marked response copies, not actual observations or ratings. Source tasks and observed responses remain unchanged; candidate teaching responses, human labels and judge suggestions are null until genuinely prepared/reviewed.

Before enabling judge suggestions, record the actual human labels, judge model/prompt/settings/version, every suggestion, agreement, confusion counts and observed bias. The proposed binary agreement target is **at least 90%**; below that target, disable automatic suggestions and retain human decisions. No agreement rate can be calculated without actual paired labels. A synthetic unit-test example of the calibration formula is not a completed calibration.

Judge assistance never determines authorization, database actions, idempotency or hard-security correctness. The answering model cannot be the sole authority judging itself. All sixty final sealed outcomes still require human final decisions, even after useful judge calibration.

A permitted development feedback example is: a draft analytics explanation treats an empty cohort as “0% delays,” or calls a percentage-point difference a relative reduction. Record that public feedback as a development defect; preserve the original response; add the relevant null-denominator or exact-ratio assertion to the existing task; run a new versioned regression. The expected correction is unknown/null for zero denominator, or the correctly named percentage-point difference. This example describes a regression workflow, not a claim that a human already supplied feedback or that a sealed failure was inspected.

## Independent sealed custody and denial proof

The implementation agent must not create, inspect or receive the final sealed questions or gold answers. A shared-context subagent, a different directory, an unguessable filename, an environment-variable flag or a JSON claim is not access isolation.

A human/custodian must establish a different controlled account, machine or execution identity whose access policy denies the ordinary coding agent and its tools. The custodian independently authors or obtains the reserved sixty tasks from independent origins, audits the required strata and zero related-group overlap, and protects raw inputs/gold/results. No such custodian or controlled storage is appointed by this local implementation.

The future custody evidence packet must include:

1. Real custodian and execution identities, timestamp, protected-storage/control description and policy version. Do not disclose credentials or item paths to the implementation agent.
2. Actual item/category counts, content checksum and source/split/scorer/rubric versions, together with the custodian's completed overlap/near-duplicate audit. Until content exists, the checksum is absent, not an empty-dataset placeholder.
3. An innocuous canary under the **same effective access boundary**, containing no questions or gold. The ordinary coding identity attempts access only to this agreed canary and is actually denied. Retain a sanitized operating-system/service denial result and the identity under which it occurred; a fabricated permission-error fixture is not proof.
4. Evidence that the controlled evaluator can read its required inputs and receive the exact frozen candidate/configuration, while ordinary coding tools cannot read the protected material. A deny result on an unrelated path does not prove this boundary.
5. An aggregate-only return contract. Allowed outputs are frozen-version references, total/category counts, success/failure totals, declared confidence interval, hard-security summary and completion/custody status. No task text, gold, raw response, item IDs, detailed failure transcript or reconstructable hints are returned to the implementation agent.

The coding workspace can validate the shape of a future summary, but cannot certify that its assertions are true. Independent authenticity, actual access denial, provenance and execution evidence remain human/custodian responsibilities. No local synthetic test or valid JSON object can pass this gate.

If protected material is exposed, stop the unseen claim, record the exposure and retain that material only as seen regression under the approved custody route. A new unseen claim requires fresh independently held origins and a new freeze. Renaming the exposed group does not repair contamination.

## Local execution and cleanup

With the project's locked local dependencies installed, a readiness audit can run without Docker:

```sh
cd "$(git rev-parse --show-toplevel)"
bash scripts/evaluation-lab.sh --audit
```

This audit reports the available 60 development tasks, zero prepared validation items and incomplete full-split readiness. Successful command execution does not mean all 150 slots exist or the independent gates passed.

With Docker Desktop running, execute the development rehearsal using a fresh output name:

```sh
bash scripts/evaluation-lab.sh --output docs/evidence/N18/development-first.json
```

The output path must be new and under project `qa/` or `docs/evidence/N18/`. Choose a new name such as `development-second.json` for a subsequent explicitly recorded replay; retain the first record. A refused existing path is a preservation safeguard. The runner provisions separate owned disposable PostgreSQL databases, imports public synthetic fixtures and executes only the permitted local development plan.

The result's `freeze` object holds the prospective plan, selected IDs, source hashes, budgets and arm settings. `dataset_audit` holds partial readiness evidence. `observations` holds actual per-task outputs; `database_lifecycle` holds actual creation/removal status. Top-level `status: completed` means the declared execution and cleanup finished with unchanged frozen sources, **not that every deterministic assertion or human criterion passed**. `source_matches_freeze` must be true before attaching the run to those bytes.

Scoring lives under `score`: read `score.denominator` (declared tasks), `score.observed`, `score.missing_observations`, `score.deterministic_passed`/`deterministic_failed`, `score.human_pending`, and `score.overall_successes`/`success_fraction`. The last two remain null while required human judgments or observations are missing. `score.confirmed_successes` counts only tasks whose declared requirements are complete; it is not the full-run success count. `score.retrieval.labelled_queries` and `relevant_label_count` identify recall denominators; `score.measurement` identifies how many actual latency/cost values were recorded.

Human-label records require `task_sha256` and `observation_sha256`; the scorer recomputes canonical task/observation hashes and rejects stale mismatches. This binding does not authenticate a real reviewer. Callers still verify the review reference, genuine human provenance and candidate/rubric versions. The standalone calibration helper only aggregates supplied labels/metadata; its caller must additionally verify those digest bindings against the actual frozen artifacts before claiming calibration.

Ordinary errors and keyboard interruption preserve bounded partial observations and trigger owned-resource cleanup. Checkpoints rewrite and flush the same new result file; they are not crash-atomic snapshots. A power loss or forced process kill can leave an incomplete/unreadable file and unknown cleanup. Preserve it, inspect owned resources, and use a new output for recovery. Terminal exit alone does not establish cleanup or passing scores.

No account credentials, opaque session tokens or confirmation grants belong in result files. Keep runtime errors bounded and sanitized. If cleanup is unknown or fails, retain that fact, stop dependent work and inspect the owned resource rather than reporting success.

A local deterministic result is a rehearsal. It does not replace the two human business-workflow demonstrations, Sprint 2 review, human rubric labels, live-model comparison, independent technical review or sealed custody. Those records remain pending until actual people/actions supply them.

## Final gate remains separate

N30 freezes the candidate commit/image digest, dependencies, data/splits, model configuration, prompts, retrieval, tool permissions, scorer, rubric and criteria. N32 independently executes all sixty sealed tasks on that freeze. Preserve the first outcomes, including timeouts and errors.

The final design threshold remains **at least 51/60 successes (85%)**, with category outcomes and a declared confidence interval. The minimum **24 hard-security scenarios must all pass separately**. Average answer quality cannot offset an authorization, cross-user, unconfirmed-action, idempotency or sealed-isolation failure. Sixty synthetic tasks do not establish a stable real-production success rate.

Post-feedback reruns of the same sealed group are seen-data regressions, not new unseen evaluations. Thresholds, weights and denominators cannot be changed retrospectively to obtain a pass. Dates, local tests and agent review cannot provide the owner's acceptance or genuine non-author human technical approval.


## N25 analysis continuation

The [quality-analysis contract](evaluation.md) adds version-bound interpretation of the existing permitted development evidence. It preserves this dataset, scorer, rubric, task denominators, one-attempt policy and isolated holdout rules. Historical first/repaired runs remain historical; a fresh current-source replay is reported separately. There are still zero prepared independent validation items and no actual human calibration.

N25 corrects the runner source manifest to include the SQL assets executed by migrations. Earlier N18 run-level manifests omitted those SQL files; their archived results remain unchanged and do not retroactively acquire that binding. Whole-node snapshots and run-level manifests are different evidence scopes. New comparison protocols also bind their reporting code and rubric before execution.

A returned execution exit0 means the runner completed its declared work and cleanup, not that every deterministic case passed or human usefulness was assessed. The quality-report command retains formalblocked/exit2 whenever required real validation, human calibration or review is missing. Neither report enables a model judge or grants release authority.
