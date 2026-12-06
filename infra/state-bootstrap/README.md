# Separate state bootstrap

This stack prepares the state bucket, encryption key and a narrow operator policy. It is not the N04 proof state or the main environment state. Terraform and provider versions are locked. The initial backend is local; concrete state and plan files are private and ignored by Git. Do not apply without the exact account/operator/budget/retention decision described in [the infrastructure plan](../../docs/cloud-infrastructure.md).

Use the credential-free local checker from the repository root:

```bash
bash scripts/cloud-plan-check.sh --output qa/n21-state-review
```

The full checker validates this stack and the main stack with synthetic mocked providers. It creates no real bucket, policy or key. `backend_configuration` is only actual output after a separately authorized apply. The state operator must be the actual bootstrap role and needs independently approved provisioning rights; this stack creates a policy but attaches it to no existing role. The bucket denies every other principal except the account-root recovery principal. The CMK policy delegates account administration; it does not grant application principals state access.

Default dedicated-key encryption plus explicit wrong-algorithm/wrong-key/customer-key upload denials protect stored objects. Native `.tflock` access allows lock deletion; the operational policy does not allow state-object deletion. State bucket version history and KMS key have `prevent_destroy`; no automatic expiration is configured for recovery history. Backup, restoration/version retrieval and retirement need their own explicit procedure and owner choices. Actual backend contention, encryption, access denial and restore behavior remain untested in AWS.
