# SG cancellation inquiry: four-hour pending-order window

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-a-02`. Version: `2`. Organization: `syn-org-a`. Region: `SG`.

Effective interval: `[2026-09-15T00:00:00Z, unbounded)`.

## P01

For syn-org-a SG orders, a cancellation inquiry may enter draft review when status is pending and the stated inquiry time is between created_at and four hours after created_at, inclusive. This version extends the previous two-hour limit to four hours. A shipped, delivered or cancelled status still makes the ordinary cancellation-review route inapplicable.

## P02

Use one authorized order lookup and calculate elapsed time from the recorded creation timestamp. Explain the eligibility result with its status and time conditions. When eligible, prepare a cancellation-question draft and await the user's decision on that exact draft; when ineligible, explain the reason without changing the record. Stop and request clarification if the inquiry timestamp is absent or inconsistent.

## P03

Use this version for policy decisions at or after 2026-09-15T00:00:00Z. Eligibility is a fictional service triage rule, not a legal entitlement, refund decision or instruction to cancel a purchase. The only possible later side effect in this project is an authorized local mock ticket; approval of a draft cannot authorize a payment or external message.
