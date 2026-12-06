# Synthetic commerce fixtures

N05 generates local, self-authored training fixtures. These are not merchant data, real customer outcomes, runtime authorization evidence, confirmed side effects or sealed evaluation material. Chinese owner guide (owner-local material).

## Reproduce and inspect

Run from the project root after the existing locked setup (`bash scripts/setup.sh`):

```bash
source scripts/env.sh
uv run --locked python -m data.generate --output data/processed/n05 --check
uv run --locked python -m data.validate data/processed/n05
uv run --locked pytest tests/data
```

Use Bash for `source scripts/env.sh`. For a fresh build, choose an unused directory:

```bash
uv run --locked python -m data.generate --output qa/n05-rebuild --seed 20261005
uv run --locked python -m data.validate qa/n05-rebuild
```

The first command above checks the already generated, reviewable fixture bytes without rewriting them. A fresh build uses no cloud, model, database, scraper or external data download. The output is deterministic under the pinned Python/tool/source versions. Changing the seed changes generated business records; it does not add diversity guarantees or establish a realistic market distribution. Generator/source edits intentionally change manifest provenance, so regenerate into a new directory and review differences.

Existing outputs with identical bytes can be checked/reused. Changed or unknown existing output and symlink/path escapes are refused. Do not delete unknown output merely to rerun a command. Temporary reproduction results belong under ignored `qa/`; the reviewed default output is under `processed/n05/`.

## Contents

- 2 organizations, 40 actors and 200 customer references, all synthetic identifiers without personal/contact details.
- 5,000 orders and 1,000 separately labelled synthetic historical tickets.
- 120 daily metric rows: every combination of 30 UTC days, two organizations and SG/SGD or MY/MYR. Numerators/denominators are retained; null means no eligible orders.
- 24 logical SOPs and 28 versioned self-authored Markdown documents. Copies and metadata preserve scope, roles, region, publication, version and effective interval.
- A manifest ties seed, fixed dates, schema/generator/data versions, sources and output byte hashes together. Hash equality proves the recorded bytes match, not that the fictional policies or distributions are real.

See [CONTRACT](CONTRACT.md) for the strict format and [data dictionary](../docs/data-dictionary.md) for domain interpretation. The validator reads artifacts independently of generator code, recomputes metrics and rejects malformed data; it does not silently drop or repair records. Hand-written and rejected cases live under `tests/fixtures/n05/`, outside the accepted corpus.

## Scope and limitations

No database migration/import, authorization API, business ticket transaction, retrieval chunk/index, live model or cloud deployment is implemented here. Historical ticket fixtures omit real session/confirmation/action-result claims; later import must explicitly map this format while preserving live-write invariants. The fixed `as_of` is part of the fixture version, not today's clock. All acceptance/learning/reviewer decisions remain separate from successful generation. No real personal data is authorized by this generator.

The existing `app-checks` workflow calls the same `bash scripts/check.sh` entrypoint, now including data lint/types/tests, exact default regeneration checks and independent validation. Remote CI remains unverified. No new dependency or workflow privilege is added.
