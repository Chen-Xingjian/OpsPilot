# SG delivery delay triage: 24-hour follow-up threshold

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-a-01`. Version: `1`. Organization: `syn-org-a`. Region: `SG`.

Effective interval: `[2026-08-01T00:00:00Z, 2026-09-15T00:00:00Z)`.

## P01

For syn-org-a SG orders, a delay inquiry starts by comparing the authorized order's promised_at with the explicitly stated observation time. An undelivered, non-cancelled order becomes eligible for a proposed delay follow-up only when that observation time is at least 24 hours after promised_at. Before that threshold, report the recorded promise and the elapsed delay without promising a new arrival time.

## P02

Read the order once within the actor's permitted object scope. If it is delivered, describe the recorded delivered_at and whether it exceeded promised_at; do not classify the parcel as still undelivered. If it is cancelled, explain that this follow-up path is inapplicable. For an eligible undelivered order, prepare one local draft that identifies the order and the observed delay; a separate authorized confirmation is needed for any mock ticket write.

## P03

The 24-hour threshold controls this fictional triage action, not the dataset's delay metric: any eligible order delivered after its promise, or still undelivered at the fixed as-of, counts as delayed. Cite this document's version and paragraph when using its rule. This version applies before 2026-09-15T00:00:00Z; do not reuse it for a later policy decision. No carrier contact, payment or customer message follows from reading this SOP.
