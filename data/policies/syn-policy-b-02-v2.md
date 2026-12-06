# SG cancellation question: 30-minute pending-order window

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-02`. Version: `2`. Organization: `syn-org-b`. Region: `SG`.

Effective interval: `[2026-09-15T00:00:00Z, unbounded)`.

## P01

For syn-org-b SG orders, a cancellation question qualifies for ordinary draft review only while status is pending and no more than 30 minutes have elapsed after created_at at the stated inquiry time. The lower boundary is creation itself and the upper boundary is inclusive. This version narrows the previous one-hour window to 30 minutes.

## P02

State the recorded status, creation time and supplied inquiry time before the eligibility conclusion. Shipped, delivered and cancelled orders fail this ordinary route regardless of elapsed time. An eligible result may produce a draft cancellation-question; an ineligible result should explain the specific condition and may identify an unresolved policy question without promising an override.

## P03

Use this version for policy decisions at or after 2026-09-15T00:00:00Z; do not rewrite the answer to an earlier historical inquiry with the new narrower window. No actual cancellation, chargeback, refund or external instruction is allowed. A ticket proposal and a positive eligibility explanation are both separate from a later authorized mock-ticket commit.
