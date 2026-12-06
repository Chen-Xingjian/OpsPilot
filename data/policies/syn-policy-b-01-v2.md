# SG delivery inquiry: 24-hour consolidation window

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-01`. Version: `2`. Organization: `syn-org-b`. Region: `SG`.

Effective interval: `[2026-09-15T00:00:00Z, unbounded)`.

## P01

For syn-org-b SG orders, the follow-up consolidation window is 24 hours after promised_at for undelivered, non-cancelled orders at the stated observation time. This version reduces the prior 48-hour waiting period to 24 hours. It remains distinct from syn-org-a's 12-hour SG threshold and is not selected merely by textual similarity.

## P02

Read the permitted order once, name its status, promise and observation time, and compare the elapsed delay with 24 hours. A delivered order needs an outcome explanation; a cancelled order is outside this delivery route. A qualifying unresolved order may receive one proposed local delivery-delay ticket, with no invented dispatch update and no claim that the proposal has been committed.

## P03

Select this version at or after 2026-09-15T00:00:00Z. The exact threshold is inclusive, while the old version's valid_to boundary is exclusive. Keep the metric's strict delivery-later-than-promise rule unchanged. Any later mock write must separately pass actor/object authorization and confirmation; no actual carrier contact or outbound customer communication is permitted.
