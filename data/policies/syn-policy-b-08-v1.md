# MY currency-preserving comparisons and amount semantics

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-08`. Version: `1`. Organization: `syn-org-b`. Region: `MY`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-b MY orders, amounts are MYR decimal strings with two fractional digits. Treat amount as the recorded order attribute only. It does not show payment settlement, refund history, carrier liability or recoverable revenue. A question asking which region has the larger monetary total requires comparable units that this corpus does not supply.

## P02

Present permitted MYR and SGD summaries in separate labeled columns or sentences rather than one ranked cross-currency total. Use decimal arithmetic for any authorized amount calculation. When a region/currency pair is inconsistent, return a validation failure instead of inferring a rate or silently changing the code. Keep counts separate from money, even when the numbers happen to match.

## P03

A zero amount is a valid fixture value but is not proof of a free replacement or completed payment. No exchange-rate source is bundled and no external rate should be invented for this SOP. Do not issue a credit, authorize a refund, create an invoice or claim that a synthetic total represents actual commercial performance.
