# SG policy conflicts and half-open version intervals

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-05`. Version: `1`. Organization: `syn-org-b`. Region: `SG`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-b SG decisions, policy eligibility requires the correct organization, SG region, published status, allowed role and effective interval. Test valid_from <= decision_time and either null valid_to or decision_time < valid_to. Apply these filters before comparing document versions or quoting a paragraph.

## P02

At the shared transition time 2026-09-15T00:00:00Z, the changed delivery and cancellation policies use version 2 only. For an earlier historical decision, use version 1 if its interval contains that time. If two versions appear valid simultaneously, stop with an ambiguity report and retain their identities for review; do not average their thresholds or select the friendlier condition.

## P03

A citation includes document_id, version and paragraph marker so that a reader can inspect the precise source. Source hashes identify bytes and do not prove business truth or successful runtime retrieval. Never present an out-of-scope syn-org-a or MY policy as an alternative governing rule merely because the SG evidence is missing.
