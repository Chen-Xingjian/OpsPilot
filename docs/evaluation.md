# Development quality analysis

N25 (delivery unit25) consolidates permitted development evidence under the existing [evaluation protocol](eval-protocol.md). This tooling records errors and limitations; it does not create validation independence, authenticate human reviewers, call a model or pass a release gate.

## Fixed evidence boundaries

The allocation remains60 development,30 reserved validation and60 reserved sealed task slots. Only the60 development tasks are currently prepared. Replaying them uses the same task IDs, expected facts, scoring rules and denominators. No question derived from their exposed sources becomes independent validation. Sealed questions and gold remain inaccessible to this workspace and its agents.

All declared historical arms remain visible. The N13 retrieval comparison is historical query-level evidence:16 public queries,12 labelled relevant passages,4zero-label cases; lexical and BM25 each found10/12, semantic and reciprocal-rank fusion each found12/12. Semantic and fusion tie on this sample; this does not establish generalization or a new current run. Recall denominators are distinct from the60workflow-task denominator.

The historical N14 deterministic-template comparison passed16/16 automatic cases. Its real-model arm was not run and human usefulness remained unassessed. No model uplift, price or billing can be derived from that row. N18 first-run53/60 and repaired58/60 deterministic outcomes differ after a ticket-fixture isolation repair; this is a harness correction, not an observed retrieval or model improvement. Two lexical retrieval misses remain in the original records.

## Freeze, execute, report

Use the project root and pinned environment. Each output directory and declared current-run file must be new; retain every earlier attempt. The frozen protocol binds the exact current-run path, so a different attempt needs a new protocol and an explicit retained attempt record. These operations require the private historical evidence bundle already present in the owner's checkout. A published code-only clone does not contain that bundle; missing evidence is an error rather than permission to fabricate results.

```sh
source scripts/env.sh
bash scripts/quality-analysis.sh prepare --current qa/n25-current-dev.json --output qa/n25-analysis-plan
bash scripts/evaluation-lab.sh --output qa/n25-current-dev.json
bash scripts/quality-analysis.sh report --protocol qa/n25-analysis-plan/protocol.json --current qa/n25-current-dev.json --output qa/n25-analysis-report
```

Preparation freezes source/data/scorer/rubric identities, explanatory classifications and the declared historical inventory and the declared current-run output path before execution. The existing runner owns local disposable databases and removes them after use. No cloud account or model call is made. A completed runner may still contain failed deterministic cases or pending human ratings; inspect its result rather than interpreting exit0 as acceptance.

The report command validates the supplied current run and produces `summary.json` plus a twelve-example `review-packet.json` inside the exclusive output directory. Exit2 means a report was created with the formal gate blocked; exit3 means local input/output validation failed. The command does not relabel incomplete evidence as a pass. Inspect the stated safe error category and preserve the first result.

## What comparisons establish

Reports preserve source and file fingerprints, all task-level changes, unchanged cases, missing attempts and original failures. The explanatory taxonomy separates retrieval miss, wrong policy version, unsupported answer, citation mismatch, denial and execution failure; security failures and missing evidence remain explicit. Correctly denying unauthorized access or declining an unsupported action is checked against the existing expected behavior and is not automatically treated as failure.

Taxonomy describes the existing scorer's results; it does not change expected facts, weights or pass thresholds. A missing observation remains in the declared denominator. Human-dependent overall success remains unknown until genuine ratings exist. A source difference is not by itself proof of causation; old results with incomplete run-level bindings are disclosed as limited historical comparisons. In particular N18's run manifest omitted migration SQL, while N25 includes those executed assets.

No default retrieval path or model configuration is tuned by this analysis. No validation selection has occurred, because independent validation items are absent. Future tuning stays development-only; freeze the candidate before validation and record every validation reuse. An AI-generated interpretation or exact digest cannot replace a real human judgment.

## Human review preparation

The packet reuses the twelve selections already declared in `evals/calibration-plan.json`. It preserves original task and actual observed-response copies, canonical hashes and the existing rubric. Planned positive/negative/borderline teaching purposes are distinct from actual case kinds and human ratings. Original responses are not overwritten with invented teaching variants. Human labels, judge suggestions and actual case kinds remain null until supplied and verified through their real provenance.

The calibration helper can validate supplied bindings and compute agreement/confusion from complete paired labels under the existing90percent target. Such arithmetic does not authenticate who rated a case, authorize external judge use or certify security/action correctness. Suggestions remain disabled here. Actual calibration of at least12permitted human-labelled examples and genuine technical review remain due.

## Publication and retained limitations

Implementation and this technical contract may be published. Generated reports, response packets, owner decisions and local evidence stay ignored under `qa/`, `evals/reports/` and `docs/evidence/`. No secret or private human record should be copied into a public artifact.

The N24 cloud, human-review and development-dependency findings are separate unresolved gates. Local development analysis does not pass cloud operation, paid-model comparison, final sealed evaluation, production business impact or owner competence.
