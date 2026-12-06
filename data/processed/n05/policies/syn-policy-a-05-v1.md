# SG effective policy selection and stable citations

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-a-05`. Version: `1`. Organization: `syn-org-a`. Region: `SG`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-a SG policy questions, select only published documents for the authorized organization and SG region whose ACL includes the actor's permitted role. Use an explicit policy-decision timestamp: valid_from is inclusive and valid_to is exclusive; a null valid_to has no declared upper bound. A higher version number alone is not an effective-date test.

## P02

For a historical question, evaluate the requested historical decision time and cite the version that contains it. For a current fixture question, state the fixed as-of used for the decision. At 2026-09-15T00:00:00Z, select version 2 of the changed delay or cancellation policy and exclude version 1. Cite document_id, version and the stable paragraph marker, preserving the exact source bytes identified by metadata.

## P03

If no eligible version or more than one eligible version exists, return a policy-evidence gap instead of blending rules. Do not import a policy from syn-org-b or MY to fill that gap. Citations establish which synthetic text was used, not that retrieval, permission enforcement or a real service decision has been tested at runtime.
