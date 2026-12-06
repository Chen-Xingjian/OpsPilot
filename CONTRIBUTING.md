# Contributing to OpsPilot

Use English for engineering artifacts, code comments, API/UI copy, commits and pull requests. Create short `codex/` branches and keep each change coherent. Describe the problem, observable behavior, acceptance criteria, risks and exact candidate revision in the pull request. Never include credentials or private owner reports in Git or PR attachments.

## Verification

```sh
bash scripts/setup.sh
bash scripts/check.sh
```

Run `bash infra/proof/check.sh` for infrastructure changes, using the pinned tools documented in [the proof guide](infra/proof/README.md). Follow [local development](docs/DEVELOPMENT.md) for actual HTTP smoke checks with both services running.

`app-checks` and `proof-checks` remain the project CI jobs. Local documentation-kit checks, node ledgers and personal acceptance records are maintained separately in the owner's workspace and are not part of a clean GitHub checkout. Record real command results and unresolved failures for the exact revision; unavailable checks remain unverified.

## Review and release

Implementation acceptance requires a real non-author human technical review and separate owner business acceptance. Assistant review and CI cannot substitute for either. Before any protected-main merge, require actual current checks and fresh eligible GitHub approval. Do not self-approve, force a protected merge, remove relevant tests, suppress findings or disable gates to meet dates. Preserve failed results and the diagnosis/fix/retest history.

Use synthetic or authorized data. Keep object authorization, confirmed writes, idempotency and source-grounded evidence within the approved scope. Runtime changes must include meaningful failure-path checks. Cloud resources, migrations, deployments and paid model calls need their own exact authorization; repository access is not deployment authority.

See [SECURITY.md](SECURITY.md) for reporting constraints. Public visibility, licensing and a release/support policy require explicit owner decisions.
