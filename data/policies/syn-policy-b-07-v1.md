# MY delay comparisons use cohort counts, not mean rates

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-07`. Version: `1`. Organization: `syn-org-b`. Region: `MY`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-b MY comparisons, each daily cohort consists of authorized MY/MYR orders promised within that UTC date, strictly before fixed as-of, with cancelled orders excluded. A delivered order is delayed only when delivered_at > promised_at; an eligible order with no delivery by as-of is delayed. Preserve the exact same cohort definition across compared periods.

## P02

For a multi-day comparison, sum eligible_orders and delayed_orders over the permitted dates and divide the summed counts; do not average rounded daily rates. Round the final decimal ratio HALF_UP to six places and return null if the summed eligible count is zero. Show each period's counts so that a small cohort is not mistaken for a large-sample service trend.

## P03

Do not combine MYR and SGD cohorts, mix organizations or replace null days with fabricated successful orders. The time window must be explicit and contained in the authorized fixture reporting range. A difference between two synthetic rates is an arithmetic example, not evidence of a service improvement, causal intervention or customer benefit.
