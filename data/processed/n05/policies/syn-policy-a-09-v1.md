# MY UTC observation boundaries and unresolved promises

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-a-09`. Version: `1`. Organization: `syn-org-a`. Region: `MY`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-a MY fixture analysis, the observation window is [2026-09-01T00:00:00Z, 2026-10-01T00:00:00Z) and the fixed as-of is 2026-10-01T00:00:00Z. All stored timestamps use UTC seconds. The right boundary belongs to the next interval, so an event at exactly as-of is not an observed event in this corpus.

## P02

State the as-of when explaining an unresolved order. A promise later than or exactly at as-of is not yet eligible for the daily delay denominator. A promise strictly before as-of on an undelivered, non-cancelled order is delayed for the metric even if a follow-up waiting threshold has not elapsed. Do not move a promise to the order's creation date to make it fit the reporting window.

## P03

Country labels do not change the fixture's UTC grouping rule. If someone asks for a local-calendar report, explain that it requires an explicitly different, reviewed aggregation definition; do not relabel a UTC total as local-day evidence. The fixed timestamps support deterministic examples, not a claim about present-day shipment status or a live incident clock.
