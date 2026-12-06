# SG incomplete order evidence and bounded clarification

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-a-04`. Version: `1`. Organization: `syn-org-a`. Region: `SG`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-a SG service answers, order identity, authorized scope and the fields needed for the requested comparison must be available before giving a definitive conclusion. For a delay calculation those fields include promised_at and the stated observation time; for a delivered order they also include delivered_at. A schema-valid historical fixture is not a guarantee that a future tool response is complete.

## P02

Perform at most one permitted lookup for the missing order evidence in this inquiry. If a required value remains unavailable, name the missing field and ask one focused clarification or return an insufficient-evidence answer. Separate a failed lookup from an order that exists but has no delivered_at because it is pending or shipped. Do not replace a missing timestamp with zero, creation time or an estimated arrival.

## P03

Do not retry under another organization, enumerate neighboring order IDs or silently widen the request. A missing field in a malformed response is a validation problem and must not be inserted into the accepted fixture corpus as a repaired record. An incomplete answer may offer a draft follow-up, but it cannot claim a successful search, confirmed delivery or completed action.
