# N05 data dictionary

Version: `synthetic-commerce-v1`; format contract: [data/CONTRACT.md](../data/CONTRACT.md). Complete Chinese reading guide (owner-local material). All records and policies are synthetic; identifiers are labels, not real identities or access grants.

| File / grain | Identity and relationships | Business interpretation |
| --- | --- | --- |
| organizations.jsonl / organization | Unique org_id; exactly syn-org-a and syn-org-b | Independent fixture scopes, no real merchant names |
| actors.jsonl / actor | actor_id; org_id; service or analyst role | Order ownership distinct from customer reference. Same-org actors can own different objects; rows do not implement runtime permissions |
| customers.jsonl / customer reference | customer_id and org_id | No names, email addresses, phone numbers, addresses or real records |
| orders.jsonl / order | order_id; org_id; owner_actor_id; customer_id; both references must match org | amount is a two-place Decimal string, not a binary float; region/currency paired SG/SGD or MY/MYR |
| tickets.jsonl / historical mock ticket | ticket_id; scoped order_id; actor_id equals referenced order owner | source_kind=synthetic_history; no claim a person confirmed a runtime write; no real support side effects |
| metrics.jsonl / day,org,region,currency | Complete unique 30 x 2 x 2 grid | eligible_orders and delayed_orders are integers; delay_rate is a six-place Decimal string or null |
| policies.jsonl / document version | document_id + version; org/region/ACL; source_path and exact digest | 24 logical SOPs / 28 version records; published synthetic policies with half-open nonoverlapping effective intervals |

Every field, required/nullable type, identifier pattern and bound is enumerated in CONTRACT. Unknown fields and duplicate keys are invalid. This fixture format is deliberately independent of later database schemas; strict live transaction constraints must not be weakened to import historical fixtures.

## Time, status and amounts

The observation window is `[2026-09-01T00:00:00Z,2026-10-01T00:00:00Z)`; `as_of` is the latter boundary. UTC timestamps use exact second precision and `Z`. An order is created inside that window and promised within seven days after creation. Promises may be later than the cutoff. Only delivered orders have delivered_at; only cancelled orders have cancelled_at. Terminal timestamps and ticket/resolution times must be ordered and strictly before as_of. No event history or valid transition execution is inferred from a final state row.

Amounts range from `0.00` to `99999.99`, with exactly two decimal places. Region/currency combinations are fixed; MYR and SGD are never added or compared as though they shared a unit. Missing money, float input, non-finite numbers and implicit coercion are rejected. Fixture amounts are order totals; tax, FX, item prices and refunds are not modelled.

## Delayed-order rate

Bucket orders by promised UTC day, within the exact selected org/region/currency. Eligible orders are not cancelled and have a promise strictly before as_of. A delivered order is delayed iff delivered_at is later than promised_at; an eligible undelivered order is delayed at the observation cutoff. Delivery exactly at the promise is on time. A later actual delivery cannot be invented to satisfy the cutoff.

Compute numerator/denominator using Decimal and ROUND_HALF_UP to six places. Zero eligible orders produces null, not `0.000000`. The independent hand fixture is four eligible orders with one late delivery, yielding `0.250000`; distractors include a cancelled order, another organization/currency and the exclusive date boundary. Rates describe this artificial cohort at a fixed cutoff and cannot establish causal claims, service SLAs or real customer satisfaction.

## Policy versions and provenance

The logical document ID is stable across version updates. A policy is effective on `[valid_from,valid_to)`; null valid_to is open-ended within this fictional policy format, not a cloud retention instruction. Four logical SOPs have two consecutive nonoverlapping versions; the remainder have one. Region, org and acl_roles are explicit. Published metadata alone does not implement authorized retrieval: later nodes must filter before candidate generation/ranking and validate final citations.

Each Markdown source has a synthetic disclaimer and stable paragraph markers. `source_sha256` identifies exact bytes copied from the local self-authored source, not an external authority or license claim. Manifest hashes cover all output files except the manifest itself; source_hashes separately cover generator, contract, catalog and original SOPs. Validator rejects unsafe relative paths, missing/extra files, changed source bytes, source/output hash mismatches and invalid record content even when an attacker refreshes a declared output hash.

## Use boundaries

The accepted fixture corpus is distinct from intentionally rejected records and hand-counted oracles. Invalid/conflicting/missing-field records remain separate test inputs with expected rejection reasons; they must not be mixed into the 5,000/1,000 normal counts. Empty/missing/foreign-scope lookups are future runtime scenarios, not evidence that access denial is implemented now. No final sealed questions, gold answers or unknown benchmark claims are created. Human review, owner acceptance and actual learning attempts remain pending their own evidence.


## Policy retrieval storage

`retrieval_indexes` records immutable configuration identity, embedding model, dimensions (256), chunker version, source-manifest fingerprint and creation time. `policy_chunks` uses the composite key `(index_id, document_id, version, ordinal)` and stores content, content/source SHA256 fingerprints, paragraph citation, original line bounds and `vector(256)`. It references both the index and existing policy version. Organization, region, exact role ACL, publication and half-open validity remain authoritative in `policy_versions` and are joined before ranking; no copied ACL becomes a second authority. The N10 schema has 21 application tables. See [retrieval contracts](retrieval.md) for the lexical model limits and ingestion invariants.


## Semantic comparison storage

N13 adds two tables at migration `0006_semantic_retrieval` (23 application tables
at current head). `semantic_indexes` binds the fixed model/configuration,
384-dimensional space, source manifest and existing lexical index.
`semantic_vectors` references both that identity and the exact lexical chunk
composite key; its content digest must agree before retrieval. Policy metadata
remains the single authorization/time/version authority. This creates no new
orders, policies or evaluation origin groups and does not mutate frozen fixtures.


## N16 immutable mock-ticket drafts

The additive `ticket_drafts` table stores `id`, actor/organization/run and confirmation scope, `payload_hash`, exact JSONB `payload` (owned order ID, fixed delivery-follow-up category, one-line summary), bound JSONB `evidence` (ruleset, citation IDs, material fingerprint), `created_at` and nullable `superseded_at`. A partial unique index permits one current draft per run; a trigger preserves identity/content and one-way supersession. Ticket summaries remain in this durable draft, linked from the ticket's unique confirmation; historical synthetic tickets remain distinct. No model-generated approval or real financial/customer effect is stored. See [mock-ticket lifecycle](mock-tickets.md).


## N17 computed analytics response

N17 (development unit 17) computes the `service-metrics-v1` response from current authorized `orders` rows; it does not import the frozen `metrics.jsonl` as a live analytics table. The original dataset and existing dictionary semantics stay unchanged. Each response contains identity/scope, one region/currency, UTC start-inclusive/end-exclusive baseline/current windows, the fixed `2026-10-01T00:00:00Z` cutoff, daily and total eligible/delayed counts, six-place rates or null, cohort status and current-minus-baseline percentage points. The difference is calculated from the original count fractions; a zero denominator makes it unavailable and a cohort below 20 is small.

`source_manifest_sha256` identifies imported fixture provenance; `snapshot_sha256` fingerprints the scoped rows selected for this calculation, before cancelled-order exclusion. `basis=current_scoped_database` explicitly avoids claiming immutable imported rows or historical event reconstruction. Guidance carries permitted source identity/version/span/checksum and an explicit evidence-gap status where necessary. No new business table, monetary aggregate or model-generated numeric field is added. Field definitions and terminology are in [analytics](analytics.md).
