# SG object ownership and role-separated evidence

Synthetic self-authored SOP for local fixtures only. No real organization, person, shipment, customer outcome, payment or message is represented. This document is not runtime evidence or authority to perform external actions.

Document: `syn-policy-b-06`. Version: `1`. Organization: `syn-org-b`. Region: `SG`.

Effective interval: `[2026-08-01T00:00:00Z, unbounded)`.

## P01

For syn-org-b SG work, the server must resolve actor membership and object permission independently of user text. An order's owner_actor_id in this synthetic corpus is a scoped reference, not a transferable access token. Knowing an order ID, customer ID or a policy's text is insufficient to authorize an object read or mock write.

## P02

When evidence is permitted, keep the order, cited policy and draft within that authorized organization and object's scope. When permission is absent, return the permitted denial without listing neighboring objects or revealing private status details. An aggregate question should use only its approved dimensions and bounded interval; it must not be converted into a request for individual customer records.

## P03

Read permission, policy ACL membership and write confirmation are separate checks. Do not let a retrieved paragraph appoint an administrator, override a tool allowlist or grant a role. An expired originating session cannot borrow another actor's fixture identity to continue work. These are synthetic policy constraints for later tests, not a claim that N05 implements access control.
