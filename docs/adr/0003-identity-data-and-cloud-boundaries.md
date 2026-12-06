# ADR-0003: Identity, scoped data and cloud boundaries

- Status: `proposed_for_N02_owner_acceptance`
- Date: 2026-10-06
- Foundation: the accepted N01 synthetic-data, permission, scope and deferred-cost baseline.
- Decision owner: project owner. Design and implementation executor: Codex. Independent implementation reviewer and sealed-evaluation custodian: real arrangements remain pending.
- Related: [architecture](../architecture.md), [threat model](../threat-model.md), [ADR-0002](0002-durable-jobs-and-confirmed-effects.md), Chinese reading version (owner-local material).

## Identity and authorization decision

Use a FastAPI BFF for the Cognito OIDC authorization-code flow with PKCE. The server validates state, nonce, issuer, audience, signature and expiry. Keep provider tokens server-side; the browser receives a Secure, HttpOnly session cookie with an appropriate SameSite policy. PostgreSQL holds shared, revocable sessions across API/worker instances. State-changing requests also validate CSRF and Origin; a shared origin is not sufficient protection by itself. Tests may use an isolated test identity mode, explicitly disabled in deployed cloud environments.

Map business subjects to server-managed memberships and roles. Derive organization and actor scope from the trusted session, not request text or model output. Enforce object authorization at API, tool, background-job, event and checkpoint boundaries. A worker carries the originating identity reference, never indefinite authority; [ADR-0002](0002-durable-jobs-and-confirmed-effects.md) governs revocation and expiry during a run. Authentication is not authorization to every object within the application.

## Data, model and telemetry decision

Use synthetic or explicitly authorized business data. Apply organization/object, region, publication and effective-date restrictions before candidate retrieval, and validate final cited evidence again. Version documents, chunks and embeddings together; carry provenance into answers. Treat retrieved documents, user text and model output as untrusted content. None can change a tool's allowlist, data scope or approval requirement.

Tools expose bounded typed operations. Analytics uses reviewed parameterized query templates, allowed dimensions/date ranges, read-only database authority and query timeouts; no arbitrary SQL endpoint is added. Persist only necessary run state and summaries. Render model/document content safely and escape or reject unsafe markup. Upload handling, if later enabled within scope, needs explicit type/size and non-executing parser controls.

Send only the minimum authorized context through the model adapter. Record selected model identity, route, version/configuration, usage and redacted failure information. Cross-region inference is a separate disclosed data-routing choice; choosing a Singapore application region does not prove all inference remains there. A deterministic test model remains labeled test-only.

Logs, traces, audit records and browser RUM exclude credentials, cookies, confirmation tokens, raw prompts/answers and unnecessary customer fields. Use identifiers and bounded redacted error metadata for diagnosis. Retention/deletion durations remain owner decisions to resolve before relevant storage/operations gates; this ADR does not invent dates or authorize indefinite retention.

## Cloud and identity separation decision

Retain the selected target of AWS Singapore (`ap-southeast-1`): EKS Auto Mode, the planned managed Argo CD capability, ECR, RDS, S3, ALB and ACM. It is a **selected route awaiting proof**, not a claim that a capability, model or exact version is currently available or compatible in that account/region. N04 must verify versions, model access/features/region and inference routing, platform/identity compatibility, actual cost estimates and budget/retention decisions before the relevant external execution.

Keep the following authorities distinct:

| Authority | Intended boundary |
|---|---|
| Business user | Cognito/BFF session and application memberships; no cloud or cluster privilege from the browser cookie. |
| CI | Scoped short-lived workload/OIDC identity, restricted to required build/deployment operations and authorized refs/environments; untrusted PR execution receives no deployment secrets. |
| Cloud operator / deployment control plane | AWS IAM / IAM Identity Center and explicit role mappings; separate from business identity and the application's service role. |
| Application worker/API workload | Least-privilege workload identity for only the required model, secret and storage operations; no general operator role. |
| Sealed evaluator / custodian | Genuinely separate access boundary for sealed inputs and gold. An ordinary repository folder or another agent with shared access is not isolation. |

Plan a public HTTPS application entrance, private RDS, restricted S3 objects, encrypted/access-controlled Terraform state and secret-store delivery. Proof resources and permanent stacks need distinct ownership/state and teardown boundaries. Paid resource creation, repository publication and access grants still require authorization for the concrete action/environment; local design approval does not provide it. Budget alerts are not a hard real-time spending cap.

## Alternatives, consequences and pending validation

| Alternative | Reason not selected now; revisit trigger |
|---|---|
| Browser-held long-lived provider tokens | Increases browser credential exposure and complicates revocation. Revisit only for an explicit client architecture requirement with reviewed token-lifetime and threat controls. |
| Per-process in-memory sessions | Simpler prototype, but loses shared revocation/state across restarts and replicas. Not suitable for the accepted shared-session requirement. |
| One identity for users, CI, operators and evaluator | Reduces setup but collapses authorization, secret and evaluation boundaries. Keep separation; no schedule-driven exception. |
| Authorize only in the UI or after retrieval | Can expose inaccessible data through tools, logs or model context before filtering. Enforce before access and again at effect/citation boundaries. |
| Local-only or cheaper cloud route | May reduce cost, but local evidence cannot prove the selected real-cloud acceptance. Revisit through an owner-approved ADR/capacity and gate change if N04 finds the chosen route unaffordable or incompatible. |

Shared server sessions and scoped data access add persistence, lifecycle and authorization checks, but make their authority auditable. N02 records architecture only. No OIDC, cloud, model-availability, cross-user denial, redaction or sealed-isolation execution result is claimed. N04 and later nodes must produce actual compatibility evidence; implementation nodes must test session expiry/logout, CSRF, scope enforcement at every boundary, malicious content, telemetry redaction and restricted identities. Revisit this ADR for a changed client, data classification, residency rule, provider route or demonstrated budget constraint.
