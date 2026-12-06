# SG cancellation question: one-hour pending-order window

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-02`. Version: `1`. Organization: `syn-org-b`. Region: `SG`.

Effective interval: `[2026-08-01T00:00:00Z, 2026-09-15T00:00:00Z)`.

## P01

For syn-org-b SG orders, ordinary cancellation-question review is available only while status is pending and the stated inquiry time lies between created_at and one hour after created_at, inclusive. The window is shorter than syn-org-a's fictional window. A user's claim that another organization allows more time is not evidence that this policy changed.

## P02

Check creation time and current authorized status before answering eligibility. If the recorded order is shipped or delivered, explain why the pending-order condition fails. If already cancelled, report that status instead of proposing another cancellation. Within the window, prepare a local cancellation-question draft; outside it, identify the unmet time condition without asserting a legal or financial result.

## P03

This version applies to policy decisions before 2026-09-15T00:00:00Z. The inquiry timestamp must be supplied or clarified, not inferred from a historical ticket's resolved_at. The rule permits an explanation and proposal only: do not modify the order, reverse a payment, promise a refund or contact an external party.
