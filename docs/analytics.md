# Operational analytics

N17 (development unit 17) adds one authenticated, read-only comparison journey to OpsPilot. The page computes delayed-order rates for two bounded historical cohorts and shows permitted guidance with source references. It uses the existing backend, database and session service. It makes no model calls and does not start the next development unit.

## Terms used on the page

| English term | Meaning |
| --- | --- |
| Baseline period | The earlier reference window in the default comparison. |
| Current period | The other selected historical window; “current” does not mean today. |
| Cohort | Orders sharing the authorized scope, region and promised-date window. |
| Numerator | Delayed orders in the selected cohort. |
| Denominator | Eligible orders in the selected cohort. |
| Percentage points | Current rate minus baseline rate, multiplied by 100. |
| UTC (Coordinated Universal Time) | The fixed time zone used for date boundaries and grouping. |
| Aggregate | Counts and rates, without individual order details. |
| Citation | A link to a permitted document passage with version and location. |
| SHA-256 checksum | A deterministic fingerprint of source or scoped data bytes. |
| LOGIN | A separate PostgreSQL account used for the aggregate query. |
| SQL (Structured Query Language) | Database query language; this feature uses one fixed parameterized query, not user-written SQL. |

## Start and use the local page

The prerequisites are the project's locked setup and a running local Docker engine. Open a terminal in the project root, the directory containing `scripts/` and `frontend/`. Keep that terminal open while using the page.

```sh
bash scripts/analytics-lab.sh
```

This command builds the current frontend, creates a fresh disposable PostgreSQL database, imports synthetic fixtures and policy passages, creates a restricted database login and serves the existing application over local HTTPS. It defaults to an **analyst** account on port **9743**. It does not start a worker. This is a local synthetic sign-in rehearsal; it does not verify the real identity provider.

| Step | Action | Expected result |
| --- | --- | --- |
| 1 | Wait in the terminal. | `Restricted analytics reader ready; aggregate queries only.` and `Workbench ready at https://127.0.0.1:9743/workbench`. The terminal stays running. |
| 2 | Open `https://127.0.0.1:9743/analytics`. | A temporary self-signed certificate may prompt a warning. Use a browser exception for this exact loopback address only; no system trust installation is needed. |
| 3 | If signed out, choose **Open sign-in page**. | The account page opens. This navigation itself is not a login. |
| 4 | On the account page, select **Sign in** once. | **You are signed in** appears, with organization `syn-org-a` and role `analyst`. |
| 5 | Choose **Open operational analysis**, or reopen `/analytics` on the same origin. | **Your session is active**, the region selector and four date fields appear. |
| 6 | Keep the defaults and choose **Compare periods**. | **Comparison ready**, the counts below, the absolute difference and permitted source guidance appear. |
| 7 | Choose **Read guidance passage 1** and then **Back to permitted guidance**. | Focus moves to the exact passage and back. Version, paragraph, source lines and checksum remain visible. |
| 8 | Return to the running terminal and press **Ctrl+C**. | The lab stops and removes its own reader login, certificate and database. Inspect any cleanup warning; a warning must not be treated as confirmed deletion. |

### Default result

These values apply to a **fresh default analyst lab** with unchanged synthetic fixtures. An old running lab or the service role has a different scope. A failed dependency is an unavailable result, never a fabricated zero.

| Field | Baseline | Current |
| --- | --- | --- |
| UTC range, end excluded | 2026-09-01 → 2026-09-08 | 2026-09-08 → 2026-09-15 |
| Delayed | 111 | 194 |
| Eligible | 114 | 206 |
| Rate shown | 97.3684% | 94.1748% |

**Current minus baseline: −3.193664 percentage points.**

Both periods use Singapore (`SG`) / Singapore dollars (`SGD`), the same organization scope, dataset `synthetic-commerce-v1` and cutoff `2026-10-01T00:00:00Z`. The difference is computed from the count fractions before display rounding. It does not prove that a change in process, carrier or staffing caused an improvement.

To explore service scope, stop the first lab and start `bash scripts/analytics-lab.sh --actor service`; sign in again. The service account aggregates only its own orders. For the default periods its denominators are 6 and 9, so the page explicitly shows a small-cohort warning. Use `--port 9744` to select another explicit loopback port. An occupied port fails instead of replacing an existing server. `--skip-build` is for checks with an already-current frontend build and must be the first argument.

## Metric contract

The only metric is `delayed_order_rate` (delayed-order rate). Orders are grouped by **promised UTC day**, not creation day. Start dates are inclusive; end dates are exclusive. Both windows must have the same length, must not overlap and must stay within `[2026-09-01, 2026-10-01)`. The per-window safety cap is 31 days; the shared fixture window and nonoverlap rule constrain the practical combinations further. Region is `SG` or `MY` (Malaysia); currency is derived as `SGD` or `MYR` (Malaysian ringgit). Monetary amounts are not aggregated.

An eligible order is non-cancelled, within the authorized promised-date cohort and promised strictly before the fixed cutoff. A delivered eligible order is delayed when actual delivery is later than its promise. An eligible undelivered order is delayed at the cutoff. Delivery exactly at the promise is on time. A period with no eligible orders has `null` rate and an unavailable difference, not zero percent. Cohorts below 20 orders are labelled small; no significance or trend is inferred.

Let `D` mean delayed count and `E` mean eligible count; subscripts `c` and `b` mean current and baseline. The rate is `D / E`. The percentage-point difference is `(Dc × Eb − Db × Ec) × 100 / (Ec × Eb)`. Counts are deterministic database results. Server rates use bounded Decimal arithmetic and six-place half-up rounding; the browser checks the same fractions with integer arithmetic. The difference never subtracts already-rounded rates, and is not `(current − baseline) / baseline`.

The cutoff defines this historical synthetic observation; it does not reconstruct an event log. The computation reads **current scoped database rows**. `source_manifest_sha256` identifies the imported fixture manifest; `snapshot_sha256` identifies the scoped rows used by this calculation, including the selected source rows before the cancelled-order exclusion. A manifest match does not claim that current records are unchanged since import. The returned `basis` is `current_scoped_database`.

## Authority and database boundary

| Role | Allowed aggregate | Unchanged boundary |
| --- | --- | --- |
| `service` | Own orders inside the current organization. | Another owner or organization is excluded. |
| `analyst` | Current organization aggregate. | No raw order access, customer export or ticket approval is granted. |
| `admin` | Current organization aggregate. | No cross-organization bypass and no bypass of explicit policy permissions. |

The API derives identity from the opaque session cookie. The existing authorization transaction holds current authority locks while a **separate restricted database LOGIN** performs the metric query. That login has no raw table privileges, no inherited role memberships, no superuser or creation privileges and no temporary-table creation permission. It can execute one fixed parameterized function, `public.opspilot_service_metrics(text,text,date,date,date,date)`. The function is `SECURITY DEFINER` (executes its fixed body with its owner's privileges), has a fixed safe search path and UTC time zone, derives organization/role from the session hash, and returns only scoped aggregates and a fingerprint. Ordinary callers do not receive the function owner's privileges.

The function's public execution grant is revoked. The owned local lab provisions and removes its random reader login explicitly; no HTTP route provisions users or database roles. The application refuses an absent or incorrectly privileged reader rather than falling back to its owner connection. The analysis connection uses read-only transactions, 1.5-second statement and 1-second lock timeouts, a 10,000 selected-row limit shared across both periods (including cancelled source rows) and bounded output. Privilege checks still matter even if a client disables the convenience read-only default. This is a local implementation; deployed database-role provisioning is a separate release responsibility.

## HTTP and browser behavior

The bodyless HTTP GET endpoint is `/api/analytics/service-metrics`. The fixed response schema is `service-metrics-v1`. The example parameters are:

```text
metric=delayed_order_rate
region=SG
group_by=day
baseline_start=2026-09-01
baseline_end=2026-09-08
current_start=2026-09-08
current_end=2026-09-15
```

No parameter can choose organization, user, SQL, cutoff or arbitrary dimensions. Unknown or repeated parameters and invalid windows return HTTP 422; missing sessions return 401; forbidden capability returns 403; unavailable verified data or reader returns 503. Responses are not cached. Successful payloads include scoped identity, common region/currency/cutoff/version, period totals and daily rows, comparison status, percentage-point difference, limits and permitted guidance. The backend response cap is 32 KiB (32,768 bytes).

The browser validates the response shape, identity, scope, dates, counts, rates, difference, references and bounds before display. It rechecks the current session before and after the request. A session, input, focus or visibility change clears previous results; cancel and the 30-second page timeout discard late responses. Source text is inert, and citations are keyboard-focusable. Results and tokens are not written to local or session storage. Empty data, small cohorts, forbidden access, unavailable service and missing guidance remain distinct states.

## Guidance and limits

Guidance uses only currently permitted, published, version-verified policy passages. General scope, time and evidence instructions may appear, with precise document/version/paragraph/source references. Service-only delay policies are not added to analyst output. The advice is limited to **how to bound a further investigation**. When no verified permitted passage exists, `evidence_gap` explicitly means missing support. Neither a metric difference nor a general methodology passage establishes a carrier, warehouse, staffing or process cause. No generated operational recommendation or real action is claimed.

For automated local reproduction, run `bash scripts/analytics-proof.sh --output qa/analytics-proof/run.json` from the project root with a fresh output filename. The command owns a disposable database, exercises the restricted login and fixed default comparison, records safe results and confirms cleanup. The output file must not already exist. This guide documents reproduction and implementation scope; it does not itself certify a successful run, live identity service, cloud deployment, model quality, production performance or human review.
