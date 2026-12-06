# Security reporting and maintenance

OpsPilot is currently a development kit; no released application or monitored security-reporting inbox is claimed.

Before repository publication, the human owner must configure and verify a private reporting route, responsible maintainer, response expectations and supported versions. GitHub private vulnerability reporting can be used if available and enabled; record its actual URL and settings in the release/security evidence. Until that route is configured, do not post sensitive vulnerabilities, credentials, personal data or sealed evaluation content in public issues.

The release gate requires a working reporting/maintenance route and an explicit support or teardown period. Confirmed credential exposure requires containment and credential replacement, not merely redacted future logs. Access, dependency and vulnerability triage follows docs/SQE_PLAN.md and docs/GITHUB_QUALITY.md.
