# SG delivery delay triage: 12-hour follow-up threshold

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-a-01`. Version: `2`. Organization: `syn-org-a`. Region: `SG`.

Effective interval: `[2026-09-15T00:00:00Z, unbounded)`.

## P01

For syn-org-a SG orders, an authorized delay inquiry is eligible for a proposed follow-up once an undelivered, non-cancelled order is at least 12 hours past promised_at at the stated observation time. This version reduces the earlier 24-hour waiting threshold to 12 hours. A negative or shorter elapsed interval supports a factual status answer, not an escalation promise.

## P02

Retrieve the permitted order, state promised_at in UTC, and identify the observation time used in the comparison. Delivered orders require an answer based on delivered_at; cancelled orders are excluded from this follow-up path. For a qualifying undelivered order, propose one mock delay ticket with the known timestamps and a concise unresolved question. Present the draft for explicit confirmation rather than representing the proposed ticket as already created.

## P03

The operational threshold does not change the metric denominator or the strict delivered_at > promised_at definition of delay. Select this version for policy decisions at or after 2026-09-15T00:00:00Z, including the exact boundary. An earlier version may be cited only for an explicitly historical decision in its own interval. Do not invent a delivery estimate, notify a carrier or offer a financial remedy.
