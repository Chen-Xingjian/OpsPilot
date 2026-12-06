# Business authorization

N09 (delivery node 9: roles and object authorization) adds authenticated, read-only business access. Authentication establishes the current user; authorization decides which operation and object that user may access. The FastAPI BFF (Backend for Frontend) derives authority from a shared PostgreSQL session and current server-managed membership. Browser parameters, model text, object identifiers and administrator status cannot choose another actor or organization.

This document describes implementation contracts, not completed acceptance or live Cognito proof. See [authentication](authentication.md) for actual-provider prerequisites and the separate HTTPS runner. The original fixed-identity [local demo](local-slice.md) remains separate. The owner-local Chinese reading companion is `docs/reports/zh-CN/ACCESS_CONTROL.md`.

## Current role and object matrix

RBAC means role-based access control: a role grants specific capabilities. Object scope adds organization and ownership predicates to those capabilities. ACL means access-control list: each policy version explicitly lists its allowed roles. Unknown roles receive no capability.

| Operation or resource | `service` | `analyst` | `admin` | Additional server conditions |
| --- | --- | --- | --- | --- |
| Order facts and committed mock-ticket metadata | Allowed | Denied | Allowed | Same organization and current user owns the object; administrator has no ownership bypass. |
| Policy metadata | Allowed if listed in ACL | Allowed if listed in ACL | Allowed only if explicitly listed in ACL | Same organization, requested supported region, published, effective at the trusted selection time. |
| `order_support` run | Allowed | Denied | Allowed | Same organization and run owner. |
| `service_analysis` run | Denied | Allowed | Allowed | Same organization and run owner; no metric calculation is implemented here. |
| Run event metadata | Workflow-dependent | Workflow-dependent | Workflow-dependent | Run ownership, current workflow capability and exact originating session. |
| Private checkpoint reads | Internal only | Internal only | Internal only | Owned permitted run and exact originating session. |
| Support-tool reads | Internal only | Denied | Internal only | Owned `order_support` run, exact originating session and owned order. |
| Administrator management, role changes or business writes | Unavailable | Unavailable | Unavailable | No management or mutation endpoint is added by this increment. |

An analyst cannot read raw orders or tickets, including their own, through these operations. A role change takes effect on the next protected transaction. The frozen synthetic corpus has `service`/`analyst` memberships and policy ACLs; adding an `admin` membership does not silently add that role to existing policy ACLs. Admin scenarios belong in separate test data, not rewritten historical fixtures.

`ticket()` reads the committed runtime `tickets` table. The imported `historical_tickets` table is a separate synthetic-history dataset and is not exposed by that route. This increment does not create tickets or runs.

## Implemented HTTP surface

HTTP (Hypertext Transfer Protocol) endpoints below are mounted under the authenticated application only when its Cognito configuration and shared session store are enabled. They use the opaque, Secure, HttpOnly `__Host-opspilot-session` cookie. The production-shaped API is distinct from the fixed-identity demo, although both modes use an order URL; the two identity modes cannot run together.

| Method and path | Successful response and limits |
| --- | --- |
| `GET /api/orders/{order_id}` | Owned order facts; money is serialized as a decimal string. No generated answer is attached. |
| `GET /api/policies?region=SG` | `{"policies": [...]}`; at most 50 eligible metadata rows. Region must be `SG` or `MY`. |
| `GET /api/policies/{document_id}/{version}?region=SG` | One eligible policy version's metadata. Version is a positive bounded integer. |
| `GET /api/tickets/{ticket_id}` | Owned committed mock-ticket metadata. |
| `GET /api/agent/runs/{run_id}` | Only `id`, `workflow`, `status`, `created_at`; requires the current role's workflow capability. |
| `GET /api/agent/runs/{run_id}/events?after=0` | `{"events": [...]}`; at most 100 rows, ordered by sequence after the bounded nonnegative cursor. |

Policy responses contain the document identifier/version, region, title, status, source-relative path, source digest and effective dates. They do not load policy passages or perform retrieval. Event responses contain only sequence, a fixed public kind and creation time. Arbitrary event `payload` is never returned; an unknown internal kind is projected as `progress` to preserve the cursor without exposing its name. This is a paged JSON read, not a persistent event stream.

There is no public checkpoint, tool-execution, administrator or business-write endpoint. Requests must use the configured HTTPS origin/host; an Origin header, when present on these reads, must match. Unsupported or duplicate query parameters are rejected, including supplied actor/org/role claims. Request bodies are rejected before route execution. Responses use `Cache-Control: no-store`, `Pragma: no-cache` and `Referrer-Policy: no-referrer`.

Errors use bounded public codes and a generated request identifier, without SQL, token values or protected fields. Invalid/unavailable authentication is `401 UNAUTHENTICATED`; a disallowed capability is `403 FORBIDDEN`; an inaccessible and an absent object share `404 NOT_FOUND`. Invalid parameters use `422 INVALID_REQUEST` (invalid origin/body uses `400`), and database failures use `503 SERVICE_UNAVAILABLE`. An empty authorized policy list is successful and does not reveal excluded records.

## Original session versus historical metadata

A fresh valid session for the same user and organization may read their historical run metadata if their current role still permits that workflow. It does not become the run's original session. Event reads, internal checkpoint reads, `tool_order()` and `tool_policies()` require the exact immutable originating session ID. Substituting a new valid session returns the same unavailable-object response; using the revoked/expired old session fails authentication.

Current methods permit authorized passive reads of a run in any stored status. Reading a completed or cancelled run, checkpoint or tool input does not allow execution, resume, confirmation, resurrection or a ticket write. Ordinary owned order/ticket reads are business-record reads, not an implicit continuation of an old run. A later worker must establish its own fresh authorization at each protected step and effect boundary.

## Shared service and transaction boundary

`backend/app/authz/service.py` provides `AuthorizationService(store)`. HTTP handlers and future deterministic tools must call these guarded services rather than reproduce an unscoped query. Its implemented entrypoints are `order`, `policy`, `policies`, `ticket`, `run`, `events`, and internal-only `checkpoint`, `tool_order`, `tool_policies`. The policy/workflow allowlists live in `backend/app/authz/policy.py`; HTTP parsing lives in `routes.py`.

Every call opens one database transaction and invokes `SessionStore.identity(connection, token)` inside it. That method locks the session, the user and all that user's membership rows in organization order, including inactive memberships. Exactly one current active membership must match the session organization. The object read uses the same connection and scoped SQL (Structured Query Language), with shared row locks. Authorization is not established by an earlier `lookup()` whose transaction has already ended.

Session revocation and changes to locked membership/object rows serialize with these reads: whichever transaction obtains the relevant authority first determines the ordering. A read that already obtained valid authority may complete before a waiting revocation commits; logout cannot recall information already delivered. A later read observes the committed change. Membership insertion by a future provisioning path must follow the same user-first membership-update protocol; this increment does not expose account provisioning.

Expiry is checked using database time after authority locks and again after scoped reads, before returning a result. Each protected transaction sets a 5-second statement timeout and a 2-second lock timeout; database unavailability fails closed. Locks coordinate database reads and updates, not future model/network calls, response arrival or an entire asynchronous job. Do not carry this transaction across an external model call or treat an earlier returned result as permanent authority.

## Policy eligibility before candidate limits

The SQL `WHERE` clause binds organization, explicit role ACL, region, `published` status, `valid_from <= as_of`, and `valid_to > as_of` or no end time. These predicates apply before ordering and `LIMIT 50`; unrelated rows cannot occupy the candidate budget and then be removed after selection. Validity is the half-open interval `[valid_from, valid_to)`.

HTTP handlers supply the server's current UTC time; clients cannot supply an `as_of` parameter. Internal callers supply a trusted UTC selection time and must not relay arbitrary client/model timestamps. The support tool derives region from an already authorized owned order. Direct policy browsing accepts only `SG`/`MY` as a narrowing filter; membership currently has no separate regional entitlement.

This increment selects eligible metadata. It does not implement BM25 (keyword ranking), vector retrieval (similarity search over embeddings), passage loading, citation validation or an LLM (large language model) call. Subsequent retrieval must apply the same eligibility before each candidate-generation branch, retain source/version integrity, invalidate stale eligibility after ACL/source changes, and reauthorize evidence before model submission and delivery.

## Startup and downstream obligations

Use the [authentication runbook](authentication.md) to supply an existing authorized Cognito configuration, trusted local HTTPS certificate, migrated disposable database and verified subject mapping. Then `bash scripts/dev-auth.sh` mounts these routes beside `/auth` and `/api/me`. No database migration, account creation or cloud resource is performed automatically. The existing HTTP demo does not demonstrate these authenticated guards, and the current frontend has no dedicated run/policy/ticket browser.

The later worker, retrieval, confirmation and write increments remain responsible for durable job execution, safe checkpoint schema/graph compatibility, lease fencing, per-step revocation checks, bounded model/tool calls, live event delivery, CSRF (cross-site request forgery) protection on writes, exact content-bound confirmation and atomic idempotent effects. Passing a passive read never replaces those controls. Actual checks, reviewer decisions and owner acceptance are recorded separately in local node evidence; this runbook reports no test count or acceptance result.

## Atomic order and policy evidence read

`GET /api/orders/{order_id}/evidence?q=...&limit=5` composes existing guards in one transaction: current session and membership, allowed order role, exact organization and owner, then policy retrieval for the order's server-derived region at database time. The response identity lets the workbench reject a session-display mismatch. Clients cannot provide region, identity, historical time or index. Existing duplicate-query rejection, input bounds, no-store responses and non-disclosing 401/403/404/422/503 errors apply. No generated answer or action is returned. See [workbench](workbench.md).
