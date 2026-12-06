# SG missing proof and single-question fallback

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-04`. Version: `1`. Organization: `syn-org-b`. Region: `SG`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-b SG answers, distinguish an absent fact from a contradictory fact. An absent order result cannot justify stating that the order was cancelled; a historical resolved ticket cannot prove current delivery; and no published matching policy cannot justify copying a rule from another organization. Identify the exact evidence required for the user's question.

## P02

Make one permitted lookup, then stop repeated retrieval if the same required fact remains absent. Ask one focused clarification that would decide the question, such as the intended inquiry timestamp, or state that the available evidence is insufficient. For a malformed tool response, explain that the evidence could not be validated and do not turn the malformed values into accepted dataset records.

## P03

Do not search adjacent identifiers, guess another actor's membership or claim success from an empty result. A follow-up draft must explicitly describe the evidence gap rather than a fabricated business outcome. This fallback does not grant permission to query unrestricted data, trigger an LLM call or send a real support request.
