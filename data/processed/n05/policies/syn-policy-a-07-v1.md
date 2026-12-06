# MY daily delay denominator and empty cohorts

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-a-07`. Version: `1`. Organization: `syn-org-a`. Region: `MY`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-a MY daily delay reporting, use only MY/MYR orders in the authorized organization. For a UTC date include orders with promised_at in that date's half-open midnight-to-midnight interval, promised_at strictly before the fixed as-of, and status other than cancelled. Group by promise date rather than creation or delivery date.

## P02

Count a cohort member as delayed if delivered_at is later than promised_at or it remains undelivered at as-of. Delivery exactly at the promise is on time. Report eligible_orders and delayed_orders beside the rate. Compute the ratio using decimal arithmetic and round HALF_UP to six places. For no eligible orders, return null for the rate and explicitly describe the empty cohort.

## P03

Do not use the service follow-up waiting threshold as the delay definition. Do not insert cancelled orders, future promises or another organization's orders into the denominator. A rate of 0.000000 requires a nonempty eligible cohort with no delayed orders; an empty day cannot be advertised as perfect service. Synthetic rates are local fixture outputs, not measured customer performance.
