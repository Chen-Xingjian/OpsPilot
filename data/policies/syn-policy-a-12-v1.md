# MY mock-ticket draft and explicit effect boundary

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-a-12`. Version: `1`. Organization: `syn-org-a`. Region: `MY`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-a MY service workflows, drafting a ticket means preparing text for review; it is not a database write or a delivered message. The draft should identify one authorized order, one allowed category, the supported facts and the unresolved question. Use delivery_delay, cancellation_question or order_question according to the evidence rather than inventing a new category.

## P02

Show the exact proposed draft and request a decision on that draft before any later local mock-ticket creation. If the actor changes the order, category or substantive payload, the old confirmation cannot approve the changed action. An execution timeout is an unknown result until the existing authorized result is checked; it is not a reason to create another ticket with a new identity.

## P03

N05 creates only synthetic historical tickets and policy files. Those records contain no live session, confirmation grant or committed action-result proof and cannot satisfy a future write gate. This document does not implement confirmation or idempotency. It never authorizes a real customer message, refund, merchant instruction or external support ticket.
