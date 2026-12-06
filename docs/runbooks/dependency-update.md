# Dependency, image and emergency release review

Use this runbook when a recorded dependency or image finding affects an OpsPilot candidate. The current release tooling is local preparation; the trusted ECR publication and protected GitOps promotion chain remains incomplete. Follow [release preparation](../release.md) for exact commands and boundaries.

## Triage the exact finding

Record the original candidate/source hash, image configuration ID, target platform, scan tool and vulnerability-database time, raw scan hash, package/version, finding identifier, severity and fixed-version information. Distinguish the application runtime, frontend builder, local PostgreSQL image and a future RDS deployment. A package absent from one deployment can be scoped out of that deployment only with actual artifact evidence; do not delete its historical finding or treat builder risk as irrelevant.

A scanner error is missing evidence, not zero vulnerabilities. Missing fixed-version information is not a reason to hide the finding. Preserve the original scan when investigating a scanner-model limitation; a documented explanation is not an approved exception. Do not assume that a fresh scan used a fresh database, or that a new tag changed the image contents.

## Prepare a bounded update

1. Read the vendor's primary advisory and release notes. Identify whether the affected package is actually present in the exact artifact and whether the recommended patch applies to the pinned version/platform. Record uncertainty.
2. Prefer a compatible fixed patch or base-image digest within the current architecture. Update lockfiles and related pins together where needed. Do not add a new service, switch the entire stack or broadly upgrade unrelated dependencies merely to make a scanner green.
3. Preserve the old candidate and first failure. Build the amended source into a new unique image/output directory; do not overwrite a previous passing or failing record.
4. Run checks proportionate to the changed risk: imports/startup, relevant application/database/frontend behavior, platform inspection and actual image scans. For runtime or privilege changes, include readiness, authorization denials, worker recovery and confirmed-write/idempotency checks. A static dependency manifest is not a substitute for inspecting the built image.
5. Generate a fresh software inventory and provenance for the new artifact and tie them to the exact image and source. Never relabel the prior scan, reuse the previous digest after rebuilding or change a score/threshold to force a pass.
6. Obtain the actual current-revision non-author technical review and, for a protected-main merge, eligible GitHub approval plus observed required checks. Agent review and owner business acceptance are separate. Missing reviewers or unsupported repository controls remain blockers at those gates.

The N22 local gate rejects HIGH/CRITICAL findings and secrets; it has no automatic waiver flag. If the wider quality policy permits an exceptional disposition, that route still needs a concrete affected scope, independent evidence, actual authorized human decision, compensating controls and expiry/recheck conditions. Implement and review the corresponding verified release control before relying on it. Editing an ignore file or adding an `approved` JSON field does not constitute that route.

## Emergency handling

Urgency does not authorize direct protected-main pushes, stale review, untrusted artifact promotion or disabling a required check. Prepare the smallest reviewed repair and clearly state which service/action is affected. Use a known compatible previously approved candidate only when its digest, configuration and current-schema compatibility are verified. Otherwise keep the affected release blocked and escalate the concrete decision to the owner/reviewer.

A rollback changes approved desired state; it does not undo deleted data or safely reverse every migration. A data restore requires its own verified backup, isolated restore target, recovery/loss boundaries and exact authority. Do not replace a live/shared database from an untested backup or a generic instruction to continue development.

## Close only what the new evidence supports

Retain before/after raw scans, exact artifacts, checks and human decisions. Update the finding with the concrete patch and retest result, or keep it open with a reason. Reassess the affected release package and refresh stale evidence. Reuse unaffected owner decisions and ask only for changed acceptance scenarios; ordinary study can remain scheduled separately.

The repository's dependency-update configuration is not proof of continuously monitored security. New findings can emerge after a scan. Review current advisories and scan data when preparing the next candidate; do not claim unattended monitoring or a vulnerability-free production environment.

Primary sources: [GitHub workflow security](https://docs.github.com/en/actions/reference/security/secure-use), [Docker build attestations](https://docs.docker.com/build/metadata/attestations/), and the exact vendor advisory linked in each finding. These do not replace artifact-specific evidence or authorize external actions.
