# Public retrieval development fixtures

`n10-dev-v1.json` is the first frozen public development query set for node N10
(policy ingestion and authorized retrieval). It contains 12 manually specified
queries: eight ranking examples, three scope-denial controls and one question
without relevant evidence. It references all 28 immutable N05 policy versions by
content hash; it does not modify that upstream corpus. The sibling `.sha256` file
records the exact query-set bytes before retrieval execution. A semantic change
requires a new fixture version and preserved original results.

The existing Markdown section labels `P01`, `P02` and `P03` identify source
paragraphs. Each positive label specifies the document ID, version, paragraph and
an exact source-text anchor. Labels were read from the source policies before
running a retriever. They are not copied from application output, and have not
received independent human review. Test contexts define trusted local setup;
they do not make a user or model authoritative for organization, role or policy
time in the runtime API.

All public N05 policies, both organization variants, all versions, and derived
questions belong to the `n05-public-synthetic-policy` development origin group.
The twelve topic source groups organize related documents but are not independent
held-out origins. None of this material or its rewrites may later be relabeled as
unseen sealed evaluation. No sealed item or gold answer was read to create these
fixtures; future evaluation needs separately controlled source origins and
evaluator access.

Use five returned passages for this fixed baseline. Evaluate authorization and
policy applicability before interpreting ranking: a forbidden scope or version
returned is a blocking boundary failure. An eligible positive label absent from
the first five results is a ranking miss. Compute Recall@5 only across the eight
cases with positive labels, retaining every query result. For denial controls,
other authorized passages may still appear; the specified forbidden passages
must not. The unknown question does not require the retriever to return an empty
list, and must not enter the recall denominator. Supported refusal and answer
quality require later generation checks; every N10 case records generation as
`not_run`.

The first local vector adapter is an untrained deterministic lexical baseline.
Its fixed-query behavior cannot establish real embedding semantics, production
relevance, live-model quality or an unseen evaluation score. Preserve all ranking
misses and scope failures; do not rewrite labels, queries, return count or source
groups to improve the reported result.

`tests/data/test_n10_corpus.py` validates the freeze, original source hashes,
manual anchors, interval boundaries, scope-denial reasons and split provenance
without importing retrieval implementation. Database integration tests separately
exercise the actual loader, index and authorization boundary.

## Disposable local rehearsal

From the repository root, run `bash scripts/retrieval-lab.sh` with Docker Desktop
running. The command creates an owned temporary local database, runs migrations,
imports the frozen fixtures, ingests 84 paragraphs twice, and executes all twelve
queries. It removes that database on exit. It accepts no database URL or shared
target. Session setup is synthetic and confined to this disposable database;
this is not a real identity-provider login test.

Use `--output path/to/new-result.json` to save a sanitized result; an existing
file is rejected so original runs cannot be overwritten. Ranking misses remain
visible in the report and metric. The exit status is nonzero for a scope/version,
label-eligibility or ingestion invariant failure; a ranking miss does not become
a fabricated passing answer score.

For an unscored historical example, run:

```sh
bash scripts/retrieval-lab.sh \
  --query "How many hours after promised_at allow a delay follow-up?" \
  --region SG --as-of 2026-09-14T12:00:00Z
```

Repeat with `2026-09-15T00:00:00Z` to inspect applicable passages at the version
boundary. Custom mode uses only the synthetic service actor in `syn-org-a` and
does not compute benchmark scores. The policy-time override is a trusted local
rehearsal parameter, never an HTTP parameter. This command has no web page;
it prints document/version/paragraph identifiers, source line numbers and text.
