# Independent N05 test inputs

These hand-authored synthetic inputs are separate from the accepted 5,000-order,
1,000-ticket corpus. They contain no customer identities, external data, sealed
evaluation items or runtime authorization evidence.

`metric-hand-oracle.json` fixes an independently counted cohort: four eligible
orders, one delayed (`0.250000`). Exact promise time is on time; the next-day
boundary, cancelled orders, another organization and another currency are
excluded. The empty cohort has a null rate. These deliberately small records
exercise the metric oracle, not the complete production-fixture row schema.

`invalid-cases.json` defines isolated mutations and expected rejection codes.
Tests rebuild the manifest's affected file hash after each mutation so a domain
defect cannot appear tested merely because a checksum failed first. Every case
must reject the entire candidate; rejected rows are never silently omitted.

Tests additionally cover malformed JSON, duplicate keys, nonfinite numbers,
state/time inconsistencies, overlapping policy versions, source/hash tampering,
unsafe paths, reproducibility and safe generator output handling. Test success
is implementation evidence, not real non-author human review or owner acceptance.
