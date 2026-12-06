# MY monetary units and bounded amount explanations

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-a-08`. Version: `1`. Organization: `syn-org-a`. Region: `MY`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-a MY records, the region/currency pair is MY/MYR and each amount is a nonnegative decimal string with exactly two fractional digits. Display the currency code together with any amount. A recorded order amount is a fixture attribute; it is not automatically revenue received, a refund due or a compensation limit.

## P02

For a permitted monetary summary, keep MYR totals separate from SGD totals and calculate with decimal arithmetic rather than binary floating point. Reject missing, mismatched or malformed currency/amount fields rather than guessing a unit. If a question asks for one combined SG-and-MY total, explain that the dataset supplies no exchange rate and offer separate currency totals within authorized scope.

## P03

Do not invent an FX rate, use order counts as currency values or interpret a zero amount as proof that a payment occurred. This SOP does not authorize charging, refunding, transferring funds or accessing a payment provider. Monetary fixture validation checks representation and scope, not the commercial legitimacy of any transaction.
