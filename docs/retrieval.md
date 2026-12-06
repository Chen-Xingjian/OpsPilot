# Policy ingestion and authorized retrieval

This local baseline imports the existing public synthetic policy corpus and
returns versioned, authorized paragraphs. It does not generate an answer or
execute an action. Human acceptance, independent technical review, real identity
provider proof and a trained semantic embedding model remain separate gates.

## Representation and provenance

`data/processed/n05` remains immutable. Its manifest identifies 28 policy versions
in 24 document families. The loader captures and hashes the manifest, metadata
and each referenced source before splitting existing `## P01`–`## P03` sections
into 84 chunks. Document/version, source hash, paragraph identifier, original
one-based line bounds and content hash stay attached. The policy table remains
the authority for organization, region, exact role, publication and validity.
Effective periods use inclusive start and exclusive end: `[valid_from, valid_to)`.

The baseline `sha256-word-count-v1` encodes lowercase ASCII word counts into 256
hash buckets and normalizes their length. This is an untrained lexical vector,
not a neural embedding, language understanding claim or fake provider result.
It has collisions, no synonym understanding and no Chinese tokenization. No
external model API or new Python dependency is used. Configuration, source
manifest, chunker and model identifiers determine the immutable index identity.
A future trained model needs its own versioned configuration, ingestion and
same-query evaluation; do not mix its vectors into this index.

`retrieval_indexes` records configuration provenance. `policy_chunks` stores
`vector(256)`, exact source/paragraph provenance and foreign keys to policy
versions. PostgreSQL constraints reject invalid dimensions, non-finite/zero
vectors, missing parents and invalid citation bounds. Migration
`0005_policy_retrieval` adds these tables and pgvector 0.8.7. Migrations 0001–0004
remain byte-for-byte unchanged. A pre-existing incompatible extension is rejected;
it is not silently upgraded. Downgrade removes only these tables and preserves
the extension because another application may use it.

## Transaction and authorization behavior

`ingest(connection, directory)` is an internal maintenance function requiring a
caller-owned transaction. It validates source bytes, takes a configuration-scoped
transaction lock, validates existing index/chunk provenance and inserts missing
chunks. Repeating the same import adds zero duplicates. Any source/config/content
or vector drift fails explicitly; the caller rolls back the complete transaction.
No web route, model tool or arbitrary source URL invokes ingestion.

`RetrievalService` reuses the live session transaction from `AuthorizationService`.
An explicit materialized candidate query applies organization, region, exact
current role, published status, effective interval, index and source-hash filters
before cosine distance ranking and return-count limits. Policy and chunk shared
locks remain held through the final session-expiry check. Denied text is never
returned to an answering component. Administrator status is not an ACL bypass.
The internal tool method additionally checks the originating session/run and
derives region from an authorized order.

A hierarchical navigable small-world (HNSW) cosine index is created for later
controlled performance work. This baseline intentionally ranks the complete
authorized materialized subset exactly: HNSW use or speed improvement is not
claimed. Approximate retrieval can lose results after filtering, as described in
the [pgvector filtering documentation](https://github.com/pgvector/pgvector#filtering).
The existing five-second statement and two-second lock timeouts bound database
operations; these are configuration limits, not measured end-to-end latency SLOs.

## HTTP contract

With authenticated application configuration and an ingested compatible index:

```text
GET /api/retrieval/policies?q=delivery%20delay&region=SG&limit=5
```

The trusted HTTPS origin and unique secure session cookie are required. Accepted
query keys are only `q`, `region`, `limit`; duplicate keys, client-supplied identity,
role, index and historical time are rejected. Query length is 1–2000 characters,
region is SG or MY and return count is 1–10. Runtime observation time comes from
the database. The trusted offline lab can rehearse historical policy time; this
capability is not exposed through HTTP or to a model.

The response has `passages`, `mode: local_lexical_vector_baseline` and
`generation_status: not_run`. Each passage contains text and citation provenance,
applicable dates, observation time, model/index identity and cosine distance.
Distance is a ranking signal, not answer confidence. Empty results do not prove
a question is unanswerable, and top-ranked text does not prove relevance.
Authentication failures return safe 401/403 errors, invalid parameters 422 and
missing/incompatible index or database failures 503. Responses are not cached;
request query strings and credentials are redacted from access logs.

No new browser page is delivered here. The authenticated endpoint requires the
separate real identity setup; the disposable command below demonstrates retrieval
without pretending to complete a real Cognito login.

## Local reproduction and development evidence

Start Docker Desktop, then run from the project root:

```bash
bash scripts/retrieval-lab.sh
```

The lab creates a fresh loopback-only, memory-backed owned database, applies
migrations, imports public synthetic data, creates clearly labelled synthetic
sessions inside that instance, imports paragraphs twice and executes the fixed
development queries. It removes its own container on exit. It never connects to
a user-supplied shared database. The first image download requires network access.
Use `bash scripts/retrieval-lab.sh --help` for the supported local rehearsal options.
The established `bash scripts/check.sh` runs behavioral, data, security, type,
frontend, dependency and secret checks, including real pgvector database tests.

`data/retrieval/n10-dev-v1.json` fixes 12 development-only cases before tuning:
eight labelled ranking cases, three denial controls and one case with no relevant
label. Scope/version failures are reported separately from ranking misses;
zero-label cases are excluded from Recall@5. Generation is not run. Results are
descriptive development evidence, not a held-out score or a trained-model result.
All public policy origins and derivatives stay in development; unseen evaluation
needs independently controlled origins. Original failures and first results stay
in owner-local evidence. No per-node quiz or human result is inferred from this lab.

## Order-context browser integration

The separate authenticated workbench calls `/api/orders/{order_id}/evidence` to read an owned order and retrieve policy passages under one live authorization transaction. It derives region from the order and returns source passages without generation. The existing standalone retrieval endpoint and frozen lexical/index semantics remain unchanged. See [workbench](workbench.md) for browser controls, local synthetic identity and the distinct real-backend versus intercepted-rendering checks.


## N13 local semantic and hybrid comparison

The N13 implementation adds offline trained semantic embeddings, BM25 keyword
ranking and reciprocal rank fusion (RRF). It does not replace the current HTTP
workbench's strict lexical-only response contract or generate an answer. The
four explicit local comparison arms are `lexical`, `bm25`, `semantic` and `rrf`.

The pinned model is the upstream sentence-transformers/all-MiniLM-L6-v2 ARM64
quantized ONNX asset. Exact upstream commit, SHA256/size, license declaration,
pooling, normalization, tokenizer and CPU runtime versions are recorded in
`data/retrieval/n13-model.json`. Downloads are an explicit setup operation; model
inference reads verified local bytes only and disables ONNX telemetry. English
quality alone is in scope. No Hugging Face account or paid model endpoint is used.
The model assets occupy about 23 MiB, separately from installed Python packages.

```bash
cd "$(git rev-parse --show-toplevel)"
bash scripts/setup-semantic-model.sh
bash scripts/hybrid-retrieval-lab.sh
```

The first command downloads missing fixed assets to ignored `qa/models/n13` and
verifies them; existing corrupt files cause an explicit failure, not an implicit
replacement. The second command requires Docker Desktop. It encodes 84 frozen
policy paragraphs before opening a database transaction, creates an owned
loopback-only database, migrates/imports, verifies repeated ingestion, evaluates
the fixed development queries, writes a fresh result beneath `qa/n13-retrieval`
and removes its database. No browser interaction or shared migration is needed.
`--output NEW_FILE` chooses a result path but cannot overwrite an earlier run.
`--model-dir` selects existing verified local assets, not a remote model source.

Expect `Owned disposable database removed.` and separate hit/miss/failure counts
for each arm. A ranking miss is preserved without pretending it is a security
failure. Any scope, source, runtime or configuration failure prevents a successful
comparison result. Missing model files require the setup command; Docker failures
require restoring Docker; a corrupted index fails closed and is rebuilt only in
this newly owned lab. Do not delete another active lab or its data to repair this
command. Ctrl+C exits the context and attempts owned cleanup; an unconfirmed
cleanup remains explicit in the failure record.

The first frozen development comparison contains the original 12 N10 cases plus
four predeclared paraphrases of existing cases. All share public development
origins; they are not independent held-out tasks or extra formal evaluation slots.
Twelve cases have relevant-passage labels; four denial/unknown controls are
excluded from Recall@5, the fraction of relevant passages among the first five
results. Initial hits were lexical 10/12, BM25 10/12, semantic 12/12 and RRF 12/12,
with no scope/configuration/runtime failures. These small synthetic observations
show no recall gain from fusion over semantics alone; retain both experimental
arms without claiming universal superiority. Unknown queries may still retrieve
irrelevant candidates; answering/abstention remains a later capability. The
reported timing measures a shared comparison, not four independent request
latencies, concurrency performance or end-to-end Agent completion.

`HybridRetrievalService` authenticates and validates an optional order before
encoding, releases all database locks for inference, then reauthenticates and
rechecks objects/policies. Both keyword corpus statistics and vector ranking use
one materialized organization/role/region/version-eligible candidate set, capped
at 512 with explicit failure above the bound. Model inputs and returned records
cannot grant scope. Current policy time stays server-controlled; historical
`as_of` is only a trusted offline lab input. Model inference is limited to 16 texts,
8,000 characters/text and 256 tokens, rejecting overlength rather than truncating.
The current 84 paragraphs have at most 109 tokens. A five-second ONNX cooperative
termination request and one-second encoder admission wait bound normal execution;
they do not guarantee an operating-system kill of an unresponsive native runtime.

Migration `0006_semantic_retrieval` adds `semantic_indexes` and
`semantic_vectors` with independent `vector(384)` storage. The original
`retrieval_indexes` / `policy_chunks` stay at `vector(256)`. Semantic rows bind the
original chunk key/content digest and model/index identity; missing, partial,
changed or incompatible rows fail explicitly. Repeat ingestion checks actual
stored vector equality. Downgrading just 0006 removes the semantic layer while
retaining the old lexical index and results; upgrading again requires semantic
re-ingestion. Tables/indexes alone do not establish live model-generated answers.
