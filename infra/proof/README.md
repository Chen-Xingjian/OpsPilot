# N04 local cloud proof

Status: **prepared for review; no account plan or deployment has run**. This
directory is a short-lived, dedicated proof of EKS Auto Mode, managed Argo CD,
and private ALB routing to the N03 health endpoint. It is not the N21 permanent infrastructure
or a demonstration that AWS access, quotas, costs, private connectivity or
application readiness have passed. See [technical verification](../../docs/TECHNICAL_VERIFICATION.md)
and the [cloud plan](../../docs/cloud-plan.md) for the decision record and gates.

## Local checks

From the repository root:

```bash
bash infra/proof/check.sh
```

The script requires Terraform **1.16.5**, Helm **4.3.0**, and Python 3 standard
library only. Local defaults use the isolated tools under `qa/n04-tools`.
CI supplies `PROOF_TERRAFORM_BIN=terraform` and `PROOF_HELM_BIN=helm` after
installing these exact versions. Optional `PROOF_PYTHON_BIN` selects Python.
No global tool installation is performed by the script.

The AWS provider is pinned to **6.67.0** with signed upstream checksums locked
for Darwin arm64 and Linux amd64/arm64. Terraform's data directory defaults to
`qa/n04-terraform-data`; `PROOF_TF_DATA_DIR` can select a separate scratch
directory. Provider initialization may read the public registry. The subsequent
validation and tests load its schema locally. Only the selected test file's
explicit mock provider is used; AWS credential discovery is disabled.

Checks cover formatting, schema validation, 12 mocked Terraform plan cases,
and 28 Helm lint/render/input cases. Negative cases reject public or malformed
source networks, absent budget/owner/authorization metadata, region drift,
cross-account bindings, mutable image tags and mutable Git references. Results
and synthetic rendered YAML go under `qa/n04-proof-checks`. The
[fixtures](fixtures/README.md) contain deliberately nonexistent images,
commits and identities. Rendering them does not establish deployability.

Helm checks parse YAML and validate supplied values, not installed EKS/Argo
CRDs. Terraform mocks neither call AWS nor verify regional availability, quota,
permissions, route reachability, ACM issuance or service behavior. Real server
dry-runs, an account plan and an actual lifecycle proof remain separate gates.

## Resource and access boundaries

| Component | Explicit proof choice |
| --- | --- |
| Network | Dedicated `10.86.0.0/16` VPC, two private AZ subnets, one NAT-only public subnet, one NAT gateway/EIP and IGW. No public node addresses. |
| EKS | Private API endpoint only; explicit verified Kubernetes minor version; standard-support policy; built-in NodePools disabled. API/audit/authenticator logs retained for an explicitly selected 1, 3 or 7 days. |
| Nodes | Custom Auto Mode NodeClass/NodePool; on-demand `m6i.large`, amd64, CPU limit 2 and memory limit 8 GiB; 20 GiB data volume, managed OS volume additional. Intended one node, with eventual controller limits rather than a hard billing ceiling. |
| Workload | One nonroot health API replica; no mounted service account token; read-only root filesystem; explicit CPU/memory limits; no worker, database or model calls. |
| ALB | One internal IPv4 ALB on the two private subnets, HTTPS 443, an existing same-account Singapore ACM certificate and approved private source CIDRs. Only the exact host and `/api/health` route are declared. |
| Argo | One managed capability, one manually synchronized Application, fixed repository URL and full commit SHA, immutable same-account Singapore ECR image digest. No self-managed Argo installation. |
| Private Argo UI/API | `eks-capabilities` interface endpoint in both private AZs with HTTPS ingress limited to the approved private operator CIDRs. No public UI fallback is configured. |
| State | Separate local `terraform/proof.tfstate`; no permanent-environment state reuse or remote backend provisioned. State and actual variable files must remain ignored and protected. |

One NAT and one intended node make this a cost-bounded experiment, not a
high-availability service. NAT outbound internet access is intentional for node
bootstrap/image access; private ingress does not imply zero outbound internet.
Cross-AZ NAT traffic may cost extra. The proof creates no VPN, peering, transit
gateway, bastion, private runner, DNS zone/record, certificate, ECR repository,
repository credential or AWS Budget. Those existing dependencies and any
additional cost must be verified before an account plan is approved.

The cluster service role has the documented Auto Mode cluster/compute/network/
load-balancing policies and `AmazonEKSBlockStoragePolicyV2`. Its trusted service
can manage supporting AWS resources; this is not an application runtime role.
The node role has only the documented minimal worker and ECR pull policies,
plus a distinct `EC2` EKS access entry and `AmazonEKSAutoNodePolicy` association.

The existing operator role receives explicit cluster administrator access for
proof bootstrap and cleanup. Cluster creator admin is disabled. The operator's
AWS provisioning permission and private routed network path are separate
prerequisites; an Identity Center Argo ADMIN assignment does not grant either.
Both organization and account Identity Center instance ARN forms are accepted.
Account instances additionally require the same application account/region;
the code checks region while actual account ownership remains to be verified.

The Argo capability role trusts the documented
`capabilities.eks.amazonaws.com` service principal with `sts:AssumeRole` and
`sts:TagSession`; it has no attached AWS IAM permission policies. The referenced
AWS contract does not document a supported SourceArn/SourceAccount condition
for this trust, so none is invented. This trust configuration and the caller's
`iam:PassRole` scope require review against the actual account before execution.

EKS owns the capability's access entry and baseline capability permissions;
Terraform does not duplicate that entry. Terraform adds workload edit access
only in `opspilot-proof`. The operator bootstrap adds the documented
`eks-access-entry:<capability-role-ARN>` group binding for cluster-wide
`get/list/watch` discovery. **This includes Secret reads across the cluster.**
Only a dedicated proof cluster with no business data or business secrets is
eligible. Verify the actual access entry/group mapping and effective RBAC
before sync. The AppProject further restricts the destination namespace and
allows only Deployment, Service and Ingress; it cannot deploy cluster resources.

## Inputs and the later authorized proof

`terraform/variables.tf` intentionally has no real-account defaults for owner,
account ID, operator role, Identity Center instance/identity, approved budget,
deadline, retention, Kubernetes version or AZs. `authorization_reference` is
an audit reference; entering a value cannot authorize execution. Validate that
the deadline is still in the future and the run window fits it before an
account plan. Budget and expiry tags are metadata, not automated enforcement.

The later execution sequence, after explicit approval, is:

1. Verify account identity, permission boundaries, regional availability,
   standard-support Kubernetes version, instance capacity/quotas, Identity
   Center instance ownership/region and actual user/group ID. Confirm the
   private operator route and DNS resolution, including return routes and no
   overlap with the proof VPC/service ranges. A CIDR allow rule alone creates
   no connectivity.
2. Confirm an owner, budget, end time, log retention and cleanup responsibility;
   review an actual Terraform account plan and its cost inventory. Protect
   local state and use only this proof directory. No script here performs plan,
   apply or destroy against AWS.
3. After an approved infrastructure apply, wait for cluster/capability/endpoint
   readiness. Verify actual private API/Argo reachability and effective access
   entries; inventory service-created resources and their IDs from the start.
4. Build, inspect and publish an authorized **amd64** image separately, then
   record its real immutable digest. It must contain the N03 application at
   `/app/backend` with `python -m uvicorn` available, support UID/GID 10001 and
   a read-only root filesystem. No such image is claimed by this kit.
5. Resolve a real reviewed repository commit containing `charts/health` at the
   declared path. Configure an approved private-repository authentication
   method if needed; no repository credentials or integration permissions are
   provisioned here. Confirm an issued same-account Singapore ACM certificate
   covers the hostname and an approved private DNS/access method exists.
6. Merge Terraform's non-secret `bootstrap_values` output with those real
   certificate/host/image/repository fields in an ignored values file. Validate
   and render the bootstrap chart again, then perform a server dry-run against
   the actual EKS/Argo CRDs. An authorized operator applies the bootstrap
   objects. The chart registers the cluster by ARN, not Kubernetes API URL,
   and creates an Application **without automated sync/prune**.
7. An authorized operator manually syncs that exact Application revision and
   verifies the internal ALB listener/security groups/certificate/host/path,
   ready target, and health response from the approved private path. Also
   verify public/unapproved paths are inaccessible. The `/api/health` response
   proves only skeleton process liveness; it does not prove auth, database or
   LLM readiness. Check the real image remains the intended digest.
8. Capture sanitized lifecycle evidence and complete cleanup within the
   approved deadline. Only those actual results can close the cloud proof.

The source-defined Auto Mode NodeClass/NodePool and IngressClassParams versions,
Ingress annotations, actual group mapping and capability behavior still need
server/live verification. There is no invented live compatibility result.

## Cleanup contract

`delete_propagation_policy = "RETAIN"` explicitly means deleting the capability
does not remove its managed application resources. Node expiry (24 hours) and
the 5-minute node termination grace period do not stop the cluster, Argo, ALB
or NAT charges; a NodePool can replace expired nodes. There is no automatic
TTL deletion or hard spend limit in this local preparation.

During a later approved teardown, first stop further sync and remove the
Application's Ingress/workload/Service while the cluster and controllers still
function. Wait for the controller-owned ALB, target groups and supporting
networking to be removed. Remove the Application/registration and bootstrap
resources, remove NodePool/NodeClass and confirm managed node/volume release.
Then review and execute destruction of the dedicated Terraform stack. Do not
remove the VPC/control plane before controllers finish cleanup. Independently
enumerate remaining charges/resources (including NAT, EIP, endpoint, log group,
roles, ALB networking and storage), and record the final outcome and retained
evidence. Any certificate, DNS, image, repository or operator access created
outside this stack needs its own explicitly scoped cleanup decision.

Terraform tags include ProofId, Owner, ExpiresAt, BudgetUSD and authorization
reference. They **do not propagate** to controller-owned resources. No custom
NodeClass/ALB tags or broad extra tag policy are added. Use the AWS-managed
cluster/NodeClass/NodePool ownership tags together with captured NodeClaim
provider IDs, volume IDs and ALB/ENI IDs, not a ProofId-only search. Auto Mode
resources created since 2026-04-22 can be hidden from ordinary EC2/EBS/ENI
describe listings while still billed. Use explicit IDs or the supported
include-managed-resources option as applicable. An empty default listing is
not cleanup evidence.

## Primary references

- [AWS provider 6.67.0](https://registry.terraform.io/providers/hashicorp/aws/6.67.0/docs)
  and [Terraform mock providers](https://developer.hashicorp.com/terraform/language/tests/mocking).
- [Auto Mode NodePools](https://docs.aws.amazon.com/eks/latest/userguide/create-node-pool.html),
  [NodeClasses](https://docs.aws.amazon.com/eks/latest/userguide/create-node-class.html),
  [block storage policy V2](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/AmazonEKSBlockStoragePolicyV2.html).
- [Managed Argo capability role](https://docs.aws.amazon.com/eks/latest/userguide/capability-role.html),
  [cluster registration and RBAC](https://docs.aws.amazon.com/eks/latest/userguide/argocd-register-clusters.html),
  [capability baseline security](https://docs.aws.amazon.com/eks/latest/userguide/capabilities-security.html),
  [private Argo access](https://docs.aws.amazon.com/eks/latest/userguide/argocd-private-access.html).
- [Auto Mode ALB configuration](https://docs.aws.amazon.com/eks/latest/userguide/auto-configure-alb.html)
  and [managed EC2 resource visibility](https://docs.aws.amazon.com/eks/latest/userguide/automode-learn-instances.html).

References were checked during local preparation on 2026-10-07; service/API
documentation is not evidence of availability or permissions in a specific
account. The caller-supplied Kubernetes version remains deliberately unselected.
