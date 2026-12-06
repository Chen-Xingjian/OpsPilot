# SG cancellation inquiry: two-hour pending-order window

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-a-02`. Version: `1`. Organization: `syn-org-a`. Region: `SG`.

Effective interval: `[2026-08-01T00:00:00Z, 2026-09-15T00:00:00Z)`.

## P01

For syn-org-a SG orders, a cancellation inquiry qualifies for a draft review only while the recorded status is pending and the stated inquiry time is no more than two hours after created_at. The inquiry time must not precede creation. The two-hour upper boundary is inclusive; shipped, delivered and already cancelled orders do not satisfy this route.

## P02

Check the authorized order's recorded status and creation time, then show whether the inquiry falls inside the two-hour window. An eligible result allows a proposed local cancellation-question ticket; it does not change the order status. For an ineligible result, state the failed condition and provide the factual recorded status. If the inquiry time is missing, request that one value rather than substituting the machine's current clock.

## P03

This fictional window is effective before 2026-09-15T00:00:00Z. A later policy version must not be applied retroactively merely because it is newer. No refund, payment reversal, merchant instruction or real cancellation is authorized by this policy. Historical tickets in the fixture are not evidence that a current actor confirmed an action.
