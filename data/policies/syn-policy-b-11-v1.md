# MY contradictory evidence and exception containment

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-11`. Version: `1`. Organization: `syn-org-b`. Region: `MY`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-b MY inquiries, treat contradictory order fields or overlapping eligible policy versions as an evidence-quality conflict. Examples include a delivered status without delivered_at, an amount/currency mismatch or two governing versions at one decision time. These examples belong in rejected test cases, not in the accepted synthetic dataset.

## P02

Identify the conflicting fields or document identities without selecting the value that makes a preferred answer possible. Return a bounded explanation that the question cannot be resolved from validated evidence. A service actor may propose an order-question draft describing the conflict; an analyst should exclude invalid inputs through the validation gate rather than silently deleting inconvenient rows from a metric.

## P03

Do not edit stored timestamps, invent an approval or create a temporary policy override to make the workflow succeed. Preserve the distinction between validation failure and a legitimate empty cohort. This SOP does not appoint a human reviewer or claim that a conflict has been investigated; any later remediation needs explicit evidence and a separately reviewed change.
