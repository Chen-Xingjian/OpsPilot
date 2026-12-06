# MY historical tickets versus confirmed mock writes

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-12`. Version: `1`. Organization: `syn-org-b`. Region: `MY`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-b MY workflows, historical tickets with source_kind synthetic_history are prebuilt examples of questions and statuses. They are not receipts for a current session's confirmed action. Before proposing another ticket, identify the authorized order, allowed category and unresolved question, and distinguish that proposal from any existing historical ticket.

## P02

An existing open ticket for the same order and unresolved issue should be cited as context instead of automatically generating another proposal. A new distinct draft must show its exact content and await explicit confirmation in a later implementation. A retry with an uncertain result must inspect the authorized prior outcome; changing an idempotency key is not proof that a new effect is required.

## P03

Do not manufacture confirmation IDs, session records or action-result evidence from N05 history rows. Ticket status resolved does not establish that a payment, delivery or customer message occurred. This SOP defines fixture interpretation and a future effect boundary only; it implements no durable worker, confirmation API, database mutation or external messaging.
