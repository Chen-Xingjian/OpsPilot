# N21 Singapore infrastructure preparation

Prepared 2026-10-29. N21 is delivery node 21: AWS infrastructure and short-lived identity. This source is a locally verified preparation package, not an account plan, provisioned environment or release approval. The earlier [N04 proof plan](cloud-plan.md) remains a separate historical experiment; never import its resources/state implicitly. The application and stack remain Python/FastAPI, React/TypeScript, PostgreSQL/pgvector and AWS Singapore.

## What the source can prepare

Infrastructure as code (IaC) describes intended cloud resources in reviewable files. Terraform 1.16.5 and AWS provider 6.67.0 remain exact, locked inputs. Two owning states are separate:

| Owner | Prepared resources and boundaries |
|---|---|
| `infra/state-bootstrap` | One private, versioned S3 state bucket and dedicated rotating KMS encryption key; native S3 locking, narrowly scoped operator policy, deletion protections. Initial state is local and sensitive. No arbitrary existing role receives a policy attachment automatically. |
| `infra/terraform` | Dedicated Singapore VPC, two public ingress/NAT subnets, two private application subnets, two isolated database subnets, routes, one NAT and IP, S3 gateway endpoint, private Argo endpoint across two zones, explicit security groups. |
| Main stack compute and identities | Private EKS Auto Mode control plane, separate cluster/node/operator/Argo/API/worker roles, Identity Center mapping, Pod Identity bindings, ECR repositories and optional exact-claim GitHub image-push role. Built-in node pools are disabled. |
| Main stack data | Private encrypted RDS PostgreSQL, forced TLS, managed administrator password, retained backups/final snapshot; separate application secret metadata only; private versioned S3 objects with bounded synthetic-data retention; bounded database/control-plane log retention; budget alert configuration. |
| Managed controllers after separate authorized bootstrap | Bounded custom NodeClass/NodePool and ALB class settings are prepared as templates. Actual nodes, volumes, load balancer/listeners/target groups and network interfaces are not literal Terraform-created resources. Count and verify them separately in both cost and teardown inventories. |
| Existing dependencies | Private operator connectivity, issued matching ACM certificate/hostname, Identity Center instance/user/group, budget notification destination, approved account/roles and optional observed GitHub claims. No VPN, DNS, domain, certificate, new user or message subscription is silently created. |

The single NAT and Single-AZ database are a bounded demonstration trade-off, not high availability. Node HTTPS egress requires a nonempty explicit set of approved IPv4 destination ranges, each /16 or narrower; no unrestricted default is supplied. Actual AWS endpoint ranges, stability and reachability remain a preflight dependency. This IP rule is not a provider-domain allowlist. A node CPU limit is eventual controller enforcement, not a billing cap. Replacement nodes may overlap. Public ALB ingress, if selected and authorized, is limited to explicit approved client ranges and HTTPS. Kubernetes and database endpoints remain private.

## Identity and data flow

OpenID Connect (OIDC) exchanges a signed GitHub job identity for a short-lived AWS role; no repository AWS access key is needed. Missing observed claims creates no publisher role. The [identity contract](../infra/terraform/IDENTITY.md) requires exact audience, subject, immutable repository/owner IDs, environment and branch. A protected environment name is not evidence that GitHub actually enforces reviews. AWS and GitHub documentation currently differ on custom claim availability; the policy follows AWS's explicit supported keys and denies when required keys are absent. Actual allowed/denied STS proof is still required.

The publisher can upload only the two project ECR repositories. It cannot apply Terraform, change cluster access, pass IAM roles, read secrets, access state or deploy application code. Pull-request validation receives no cloud role. The human-operated provisioning/bootstrap role is separate and its effective permissions, permission boundary and organizational restrictions remain unverified.

Pod Identity supplies temporary credentials to a named service account in the exact cluster and namespace. API and worker roles read only their own application secret and approved document prefixes; the worker writes only a separate artifact prefix. They cannot read the RDS administrator secret or state bucket. The document bucket uses a second rotating customer-managed KMS key, separate from state. Pod key access is constrained to S3 in Singapore and the permitted object prefixes; bucket keys are disabled to retain per-object encryption context. Worker multipart writes need key data-key generation/decryption but receive no new S3 read grant on the artifact prefix. No secret value or database password is written by Terraform. Creating metadata does not populate a usable credential, create SQL roles, grant row access, configure rotation or prove AWS access. Cloud application code still needs a reviewed credential retrieval/refresh path.

Managed Argo CD administration uses IAM Identity Center; business login uses Cognito. They are distinct. Argo namespace write scope does not remove the service's broader cluster discovery/read surface, including Secrets under its managed access baseline. Use a dedicated demonstration cluster and validate both assigned and unassigned users before exposure. No duplicate Auto Mode load-balancer controller or Pod Identity agent is installed.

## Boundary between infrastructure and working application

| Boundary | Existing local evidence | Still required before cloud workload promotion |
|---|---|---|
| Database | Local ownership-checked N20 PostgreSQL and existing migrations | Actual RDS18 engine/orderability/pgvector checks in the selected account, TLS CA verification, least-privilege SQL roles, explicit backup/restore and migration authority. Terraform does not install extensions or execute SQL. |
| API and worker | N20 deliberately accepts only `n20-local` host/ownership rules and loopback origin | A separately reviewed cloud runtime profile; do not remove the local safeguards. Durable worker behavior against shared RDS needs actual proof. |
| User login | Seeded local server sessions, external exchange refused | Real Cognito configuration, callback origin, secure cookies and positive/negative identity proof. No fake local session is promoted. |
| Secrets | Metadata and exact IAM access prepared | Populate scoped credentials through an authorized secret store procedure; retrieval/rotation refresh integration and denial proof. |
| HTTPS routing | Local TLS gateway; static NGINX web | Actual Auto Mode ALB controller/CRD compatibility, ACM and same-origin paths, per-target TLS handling for TLS API versus HTTP web, trusted forwarding/body/time limits, streaming/reconnect checks. The local chart is not a cloud release chart. |
| Release | N20 exact local image IDs and retained scans | Resolve applicable HIGH/CRITICAL image findings, eligible human review, immutable ECR digest, approved release and actual smoke evidence. |
| GitOps | Infrastructure and capability/mapping source | Controlled repository credentials/connection, application manifests and promotion workflow belong to the next release scope; none is deployed here. |

Do not change the N20 guards to make a cloud hostname pass. No business-cloud readiness result follows from `terraform validate`, mocked plans, a green health endpoint or source policy assertions.

## Local reproduction

Use macOS arm64, Terminal and Bash. No Docker or AWS login is needed. The installer and first provider initialization download pinned public files over HTTPS; the check itself uses mocked AWS providers. Commands below create no AWS resources:

```bash
bash
cd "$(git rev-parse --show-toplevel)"
source scripts/env.sh
uv run --locked python -m scripts.setup_cloud_tools
bash scripts/cloud-plan-check.sh --output qa/n21-owner-first
```

Expected stage messages identify each stack and `fmt`, `init`, `validate`, `test`. Successful final output is `passed: .../qa/n21-owner-first/summary.json`. Read its `status`, command exit codes, `account_plan: false` and `apply: false`; individual test logs show passed and failed mock cases. AWS authentication, real permissions and account network traffic are not instrumented claims in this report. Provider downloads are public network operations.

Every run needs a new immediate `qa/n21-*` directory; existing logs are never overwritten. The checker copies only source/lock/test/template files to a fresh directory, excludes concrete variable files and state, strips inherited cloud credentials and Terraform overrides, disables backend initialization and accepts only explicit default AWS mock/plan test fixtures. No apply or real account-plan command exists in this wrapper. Test fixtures contain synthetic identities, never selections or spending authorization.

If initialization cannot download the exact provider, retain the failed folder and restore normal HTTPS access; do not disable certificate checking or change pins. If format/schema/policy checks fail, inspect that stage log, repair the actual cause and use another output directory. Ctrl-C terminates the owned child process group and records interruption/failure; it never turns into a pass. Executable source or template changes during execution invalidate the result. The Terraform tool remains in `qa/n21-tools`; nothing is installed globally. There are no cloud resources to clean after this local check. Retain evidence; optional local caches can be removed later by exact directory selection.

## Account plan and execution checklist

This is a list of prerequisites for a later concrete execution decision, not a request for them during deferred acceptance:

1. Select the real account, short-lived operator roles, exact environment, Singapore zones and private access route. Verify actual STS identity/role and region; synthetic test values are prohibited.
2. Select budget, maximum charged runtime, retention/deletion choices, cleanup owner and alert destination. Refresh the complete [cost model](../infra/terraform/COSTS.md). The Environment-filtered monthly alert covers only resources with an activated matching cost-allocation tag. Controller-created nodes/ALB and shared state costs are not established coverage; account-level monitoring remains due. Budget notifications detect spend with delay; they cannot stop costs or guarantee delivery.
3. Verify selected EKS standard-support version, RDS engine/class/storage orderability and pgvector compatibility in the account. Record source timestamps, quotas and failure/denial evidence. A regional release note is not account evidence.
4. Approve the separate state bootstrap plan. Execute under the exact allowed state operator; the bucket's principal restriction otherwise locks out that role. Preserve the initial local state with restrictive permissions and an encrypted, controlled backup. Never commit/upload raw plan or state. Attach the reviewed state-access policy explicitly through the authorized administrator. Root principal key delegation is a recovery boundary, not runtime access.
5. Initialize the main S3 backend only with actual bootstrap output: exact bucket, `n21/demo.tfstate` key, Singapore region, encryption key, allowed account IDs and native lock. Verify two competing operations cannot acquire the same lock; mock checks cannot prove this. Workspace switching is not supported by this narrow policy. Bootstrap state remains separately owned and is not overwritten with main state.
6. Produce an actual account plan, retain its digest and inputs privately, inspect additions/replacements/deletions, estimate all controller-created resources and refresh review. A saved plan contains configuration and potentially sensitive material. Obtain exact execution authority tied to that plan and resource/cost window; no empty template grants authority.
7. Apply only that current reviewed plan after all dependent gates pass, then capture actual resources, identity claims without tokens, connectivity/denial checks, costs and cleanup inventory. Stop if target, exposure, resource effects or prerequisites differ. N20 image findings and missing real review remain release blockers.

## Retention, rollback and teardown

Terraform rollback is not undo for database contents. Review a new plan to restore infrastructure configuration; compatible image rollback and database restore require distinct evidence. The templates do not supply an automatic cleanup schedule. Expiry tags are reminders, not deletion mechanisms.

For later authorized teardown, stop new work and reconciliation first; record the current images/schema, snapshot requirements and every owned resource ID. Delete the owned application Ingress while Auto Mode still operates, verify load balancer/listener/target groups/interfaces are gone, then remove bounded node workloads/NodeClaims and verify instances/volumes including Auto Mode managed-resource visibility. Remove Argo capability and endpoint after its retained application resources are accounted for, then remove cluster and owned IAM/access associations, NAT/EIP, routes and VPC only when dependencies are gone.

RDS deletion protection and Terraform `prevent_destroy` deliberately require a separately reviewed retention change. Check the final snapshot is taken and restorable, retain approved automated backups and record continuing charges; do not set `skip_final_snapshot` or force-delete the bucket to make cleanup pass. S3 current/noncurrent synthetic objects and incomplete uploads follow the explicit lifecycle; state history, tagged release images, snapshots and secrets have separate retention. Secrets use a recovery window. Keep state bucket/key until all managed resources and retained-data decisions are reconciled; key deletion must not make retained encrypted state unrecoverable. Nonempty buckets/repositories will refuse forced destruction. Remove shared dependencies only under their own authorization.

After teardown reconcile IDs, tagged and controller-created resources, volumes/snapshots, ALB/ENIs, NAT/IP/endpoints, retained data/logs/images/secrets/KMS and delayed billing. An empty cluster or default EC2 list does not establish zero spend. Costs are estimated until actual billing observations exist.

Sources: [Terraform S3 backend and lock permissions](https://developer.hashicorp.com/terraform/language/backend/s3), [provider mocking limits](https://developer.hashicorp.com/terraform/language/tests/mocking), [AWS state guidance](https://docs.aws.amazon.com/prescriptive-guidance/latest/terraform-aws-provider-best-practices/backend.html), [Auto Mode load balancing](https://docs.aws.amazon.com/eks/latest/userguide/auto-configure-alb.html), [managed Argo prerequisites](https://docs.aws.amazon.com/eks/latest/userguide/argocd-create-cli.html). Exact identity/resource sources and dated prices accompany the infrastructure files.
