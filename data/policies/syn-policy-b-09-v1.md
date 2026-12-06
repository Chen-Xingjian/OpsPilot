# MY timeline interpretation without local-day relabeling

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-09`. Version: `1`. Organization: `syn-org-b`. Region: `MY`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-b MY evidence, the dataset uses UTC timestamps and the fixed as-of 2026-10-01T00:00:00Z. A status describes the synthetic snapshot at that cutoff; it is not a live query result. Delivered and cancelled timestamps must belong to the observation history before as-of and cannot be inferred from a ticket's resolution time.

## P02

For a requested date, use the UTC half-open interval from midnight to the next midnight. An order promised exactly at the next midnight belongs to the next date; delivery exactly at the promise is on time. Promises at or beyond as-of are outside the eligible delay cohort. Explain these boundaries when a user expects a creation-date or local-calendar report.

## P03

Do not relabel UTC aggregates as Malaysia local dates or shift timestamps without a separately specified transformation. A pending order with a future promise does not indicate a breach at the fixed cutoff. A synthetic historical ticket marked resolved is not proof that an order completed or that any real customer was notified.
