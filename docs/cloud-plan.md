# N04 Singapore proof plan

Prepared 2026-10-07. Owner reading version: complete Chinese plan (owner-local material). This is a local preparation package, not an executed cloud proof or spending approval. Node status and actual results remain in BACKLOG.json (owner-local material). Scope: N04-AC01–AC08; use the [proof files](../infra/proof/README.md), [architecture](architecture.md), owner register (owner-local material), and GitHub profile (owner-local material).

## 1. Target and decisions still required

| Input | Actual decision / next evidence |
| --- | --- |
| Region / environment | `ap-southeast-1`; proposed disposable `opspilot-proof-n04`, exact name pending |
| AWS account / principal | `null`; record actual 12-digit account and short-lived operator role after owner supplies the target; no credential material in Git |
| Monetary authority | Total ceiling, currency, model sub-budget, monthly ceiling and authorization reference are all `null`; section 4 examples are not approved ceilings |
| Time / cleanup | Start/end, maximum live hours, retain-until, log/evidence retention and named cleanup availability are `null`; proposed 6-hour proof, 3-day logs, 7-day image retention need owner selection. The draft accepts a proof window of at most 24 hours and log retention of 1/3/7 days; these constraints do not approve any choice |
| Access / prerequisites | Private operator network path and CIDR, available AZs, issued ACM certificate ARN and matching hostname, existing ECR image digest, Identity Center instance/region and real user/group mapping: pending |
| GitHub / reviewer | Exact repository/account/visibility/plan, repository authentication route, eligible non-author human and exact-revision review: pending |
| Models | Exact generation model/profile and permitted processing regions, embedding model, account entitlement/quota and selected-model prices: pending |

The owner's request to continue N04 authorizes local preparation. It does not select these values. Missing budget/account blocks paid execution; missing private access/certificate/image/SSO prevents a meaningful deployable plan. Reusing existing resources requires identifying their owner, permissions and costs; it is not an assumption that they exist or are free.

## 2. Minimal inventory and ownership

| Resource / quantity | Proposed effect and ownership |
| --- | --- |
| Dedicated proof VPC; 2 private subnets in distinct AZs; 1 public subnet; route tables, security groups, IGW | Terraform proof state only; no shared VPC imported. Public subnet is for outbound NAT, not public application access |
| 1 zonal NAT gateway + 1 Elastic IP | Private-node outbound access. A single NAT is a deliberate short-lived, non-HA proof choice; cross-AZ traffic can charge. No public node addresses |
| 1 EKS Auto Mode cluster | Standard-support Kubernetes version must be checked against the target account/region before selection. Private Kubernetes API only; no provisioned control-plane tier, extended-support version or duplicate controller |
| 1 custom NodeClass / bounded NodePool | `m6i.large`, Linux/amd64, On-Demand; planned CPU limit 2 and one health pod. Built-in pools disabled. Managed node and associated root/data EBS charges are additional; 20 GiB configured data volume does not describe the separate OS volume |
| 1 private `eks-capabilities` interface endpoint in 2 AZs | Restricts managed Argo UI/API access; two endpoint-AZ hours are charged per elapsed hour. Private DNS and operator connectivity must be verified |
| 1 managed Argo CD capability + 1 Application | Identity Center ADMIN/EDITOR/VIEWER mappings use actual approved user/group IDs. Destination uses the cluster ARN; one reviewed source revision/digest. Deployment writes target the proof namespace; target discovery/health additionally needs cluster-wide read, including the cluster's Secret read surface |
| 1 internal HTTPS ALB, listener, target group and security-group rules | Auto Mode-managed `eks.amazonaws.com/alb`; two private subnets. Existing matching ACM certificate required. No public ALB, new domain, DNS write or public listener is included |
| 1 API health Deployment + ClusterIP Service | One replica from an existing immutable ECR image digest; `/api/health` proves routing/process scope only. No worker, database, business data or Bedrock call inside this workload |
| Proof IAM roles/access entries; CloudWatch log group | Separate operator, cluster, node and capability identities; API/audit/authenticator logs with explicit retention. Pod has no business/model privileges |
| Existing dependencies, not created here | Private operator connectivity, ECR image/repository, valid certificate/hostname, Identity Center principals, Git repository/authentication and any evidence-storage destination need exact references |

Terraform owns AWS proof resources; the manifest/GitOps layer owns Kubernetes resources. The internal ALB and node instances are controller-created resources, still part of the charge/cleanup inventory. Do not adopt this temporary state into permanent N21 infrastructure. RDS/pgvector, application S3 data, Cognito, production Secrets Manager/KMS, business API/worker, production delivery and public ingress are later scope. Adding any prerequisite such as VPN, bastion, domain or repository requires an updated inventory/cost/access plan.

Private operator access must reach the Kubernetes API, internal ALB and Argo endpoint with working DNS and TLS. A private ALB smoke demonstrates private HTTPS routing, not the later public release path. A certificate can cover a private target without making it publicly reachable; creating or validating certificates/DNS is not included. [Argo private endpoint and Identity Center prerequisites](https://docs.aws.amazon.com/eks/latest/userguide/argocd-create-cli.html), [Auto Mode NodeClass](https://docs.aws.amazon.com/eks/latest/userguide/create-node-class.html).

## 3. Permission and secret boundaries

| Identity / phase | Minimum reviewed scope to verify |
| --- | --- |
| Read-only account preflight | STS identity; regional EKS versions/capabilities, EC2 AZ/instance offerings/network/endpoint services and quotas; inspect supplied IAM roles/policies, ACM certificate, ECR digest and Identity Center IDs. Read access does not prove create/delete rights |
| Provisioning operator | Short-lived owner-approved role for proof-tagged VPC/network/EKS/log resources; scoped IAM role creation/pass-role and access-entry/capability administration. Check SCPs, permission boundaries and explicit `iam:PassRole` targets/services. No generic administrator credential is assumed |
| Auto Mode roles | Cluster/node permissions from the current documented Auto Mode contracts, restricted where supported. Custom NodeClass requires the appropriate EC2-type EKS access entry. Do not install a second ALB controller or Pod Identity agent |
| Capability role and users | Trust `capabilities.eks.amazonaws.com` for documented assume/tag-session operations; access only the dedicated target EKS cluster and approved repository credentials/connections. Target discovery/health requires cluster-wide get/list/watch, including Secrets; deployment writes remain proof-namespace scoped, with the AWS-managed baseline additionally allowing namespace/Argo CRD operations. Put no other workloads or secrets in this disposable cluster. Map real Identity Center principals and verify both an allowed user and an unassigned user's denial |
| Model proof identity | Separate least-privilege Bedrock role restricted to the selected model/profile and approved destination regions, finite input/output/call limits. No paid invocation until the model budget/authority is explicit |
| CI / release | N03 PR checks remain read-only and have no AWS identity. A future release identity needs exact repository/environment OIDC claims and target role; no deployment role or GitHub secret is created in this node |

Use local short-lived credential providers. Save only sanitized account/role/resource references and results; no access keys, session tokens, full JWTs, repository private keys or raw sensitive prompts. A policy template is not proof that effective permissions work. The actual human technical review remains due before implementation acceptance.

## 4. Regional rates and reproducible estimates

Rates below were read from AWS's **public, unauthenticated Singapore On-Demand catalogs on 2026-10-07**. They are USD before taxes; no currency conversion, discounts, credits or free-tier allowance is assumed. This is an estimate, not a quotation or measured bill. Reprice before apply if the date/specification changes.

| Charge | Verified USD rate | Catalog SKU |
| --- | ---: | --- |
| EKS standard control plane | 0.10 / cluster-hour | `FCCKZFRYQFAGPWQN` |
| `m6i.large` Linux shared On-Demand EC2 | 0.12 / node-hour | `822PZ4YJWTNA96CQ` |
| Auto Mode management for `m6i.large` | 0.01440 / node-hour, additional to EC2 | `84A6QP77A4XDDHKJ` |
| EBS gp3 provisioned storage | 0.096 / GB-month; extra IOPS/throughput excluded | `X8SY8CJFS8WV7VQN` |
| Argo capability / managed Application | 0.03642 / capability-hour + 0.001803 / Application-hour | `3BJYS34SVFXNKUX3` / `JBST6JJ2KE9NZ92E` |
| Application Load Balancer / LCU | 0.0252 / ALB-hour + 0.008 / LCU-hour | `UXD3JNG6UAM79CW6` / `45KY3J5YX2QM6KS7` |
| Zonal NAT gateway / processed traffic | 0.059 / gateway-hour + 0.059 / GB | `98TA3WPUP3A4AH4Y` / `E9U985ZGMWKXKT47` |
| Public IPv4, in use or idle | 0.005 / address-hour | `C8D8VMQRDHMB9KRU` / `6H23B5MFAG22ZMYA` |
| PrivateLink interface endpoint / first PB of processing | 0.013 / endpoint-AZ-hour + 0.01 / GB | `ZW3HVQKP8FYZ6Y6K` / `5APZT8JXA5B8ZYFH` |
| Regional EC2 transfer | 0.01 / billable GB per charged side | `2V9AQD6BJZGREWCD` |
| CloudWatch standard logs: ingestion / storage / Logs Insights scan | 0.70 / GB; 0.03 / GB-month; 0.007 / GB scanned | `ZEKCE7VGMSM5XZPW` / `RKCBFFXUWXG8KUQY` / `Q6A7EP9HFGQMKFWC` |
| ECR private image storage | 0.10 / GB-month | `7V2YHG7PQ82BEXNB` |
| S3 Standard storage / PUT-LIST / GET, if later approved | 0.025 / GB-month; 0.005 / 1,000 requests; 0.0004 / 1,000 requests | `M6MTARCQFUQBQ2V3` / `VHRJWKRHEA6VHEFY` / `T469UNPYX78434EG` |

Catalog sources and versions: [AmazonEKS](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEKS/current/ap-southeast-1/index.json) `20260928194255`; [AmazonEC2](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/ap-southeast-1/index.json) `20261006172454`; [AWSELB](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AWSELB/current/ap-southeast-1/index.json) `20260911124544`; [AmazonVPC](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonVPC/current/ap-southeast-1/index.json) `20260917190528`; [AmazonCloudWatch](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonCloudWatch/current/ap-southeast-1/index.json) `20260922021715`; [AmazonECR](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonECR/current/ap-southeast-1/index.json) `20260911124425`; [AmazonS3](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonS3/current/ap-southeast-1/index.json) `20260928230416`. Public catalogs were fetched with system curl after the local Python certificate store rejected TLS validation; certificate verification was not disabled. No account API or resource operation was involved.

For the proposed inventory, define `H` as charged live hours, `N` as charged node-hours, `G` as total charged gp3 GB-hours, `L` as LCU-hours, `A` as Application-hours, and `X` as charges still to be priced. Use 730 hours only to normalize a planning month; actual metering/proration governs the invoice:

```text
C = H × (0.10 + 0.03642 + 0.0252 + 0.059 + 0.005 + 2 × 0.013)
  + N × (0.12 + 0.01440) + G × 0.096 / 730
  + L × 0.008 + A × 0.001803
  + NAT_GB × 0.059 + VPCE_GB × 0.01 + billable_regional_GB × 0.01
  + log_ingest_GB × 0.70 + log_GB_hours × 0.03 / 730 + log_scan_GB × 0.007
  + image_GB_hours × 0.10 / 730 + X
```

**Illustrative quantities only:** one node for all `H`; one Application; one LCU each hour; **100 GiB total gp3 allowance** (20 GiB data plus 80 GiB costing headroom, not an assertion about the actual OS volume); 5 GB NAT traffic; 1 GB endpoint traffic; 5 GB cross-AZ traffic charged on two sides; 1 GB logs ingested/scanned and held 72 hours; 1 GB existing ECR image held 168 hours. Baseline gp3 performance only. All resources, including provisioning and teardown waits, count toward live hours. NodePool limits are not hard billing caps, and replacement nodes can overlap.

| Example | Priced subtotal | What is still additional |
| --- | ---: | --- |
| 6 charged live hours | **$3.59 + X** | Model calls, actual OS-volume/performance variance, operator network/DNS/certificate/authentication dependencies, internet egress and any extra services |
| 24 charged live hours | **$10.95 + X** | Same exclusions; this example keeps the same bounded total traffic/log/image quantities, not a daily traffic rate |
| 730-hour baseline left running | **$298.55 before variable usage + X** | Same one-node/one-LCU/100-GiB assumptions; this is not the approved monthly budget |

No complete monetary ceiling can be proposed as ready for approval until `X` is resolved for the selected resources and model. A contingency and cleanup allowance should be added to the complete estimate; neither is a guaranteed cap. The proof currently includes no new S3 bucket, Route 53 zone/domain, ACM/Private CA, Secrets Manager secret, custom KMS key, VPN/bastion, AWS Budgets resource or paid model request. Their absence from IaC means **not provisioned**, not globally free. Existing shared costs and any newly required dependency must be attributed explicitly. [ACM pricing](https://aws.amazon.com/certificate-manager/pricing/), [Route 53 pricing](https://aws.amazon.com/route53/pricing/), [EKS billing components](https://aws.amazon.com/eks/pricing/).

One NAT is retained in this draft. Replacing it with service interface endpoints is a different reviewed network plan: each endpoint in two AZs adds `$0.026/hour` before traffic, and the complete ECR API/DKR, STS, EC2/EKS, logs and other dependency paths must actually work. An S3 gateway endpoint can avoid some NAT processing without replacing every outbound path. Public node IPs or a self-managed NAT host are not silent cost substitutions. [NAT pricing considerations](https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-pricing.html).

## 5. Model proof remains separate and unpriced

All rows are documentation-derived candidates, not selected models or account access evidence. Actual selected model, authority, price, latency and quota remain `null`.

| Candidate / exclusion | Current documented route and required decision |
| --- | --- |
| Nova Lite: base `amazon.nova-lite-v1:0`; candidate profile `apac.amazon.nova-lite-v1:0` | Singapore is Geo cross-region only. Converse, response streaming and client-side tool calling are documented; native structured outputs are not. The current Bedrock card lists the APAC profile and Singapore-origin routing to Tokyo, Seoul, Osaka, Mumbai, Singapore and Sydney. Public documentation does not prove account access or approved routing: confirm the exact profile and destinations with regional List/GetInferenceProfiles before live selection. [Model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html), [AWS Connect reference](https://docs.aws.amazon.com/connect/latest/adminguide/create-ai-prompts.html) |
| Text alternative: `global.anthropic.claude-haiku-4-5-20251001-v1:0` | Singapore `bedrock-runtime` route is Global only, not in-region. Converse, streaming, client-side tools and structured outputs are documented on that endpoint. Needs explicit global-routing choice, actual lifecycle/entitlement and price checks; it is not an automatic fallback. [Model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-haiku-4-5.html) |
| Bilingual embedding candidate: `cohere.embed-multilingual-v3`; English-only alternative: `cohere.embed-english-v3` | Singapore in-region Invoke, not Converse or a cross-region profile. Document/query requests use their respective `input_type`; chunk within the documented 512-token input limit. Access/Marketplace entitlement and pricing remain unverified. [Multilingual](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-cohere-embed-multilingual.html), [English](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-cohere-embed-english.html) |
| Not adopted as Singapore-local defaults | `amazon.titan-embed-text-v2:0` does not list Singapore; `cohere.embed-v4:0` lists Singapore through `global.cohere.embed-v4:0`; old Claude 3 Haiku has lifecycle/EOL versus availability-table inconsistencies and is not a new default. Resolve actual lifecycle rather than selecting an old name from a region table. [Titan V2](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-titan-text-embeddings-v2.html), [Cohere V4](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-cohere-embed-v4.html), [Claude 3 Haiku](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-3-haiku.html) |

A Singapore client endpoint does not prove Singapore-only processing. A requirement for Singapore-only generation would leave this candidate matrix unresolved until a suitable route is verified; do not silently switch regions or APIs.

The public Bedrock catalog contains prices for names that do not establish this account's supported route. Do not convert a catalog entry into model selection or residency approval. Set `C_model = input_tokens × selected_input_USD_per_million / 1,000,000 + output_tokens × selected_output_USD_per_million / 1,000,000 + separately priced embedding/other features`. Include retries in finite call/token totals; no unbounded streaming, automatic cross-region fallback or provisioned throughput. Exact workload/call limit/output cap and model sub-budget must be agreed before paid smoke. Local fake responses remain explicitly local evidence. [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/).

## 6. GitHub read-only preflight, currently not run

The project has a local Git boundary established in N03 and no configured remote. The repository target is unknown. After the owner supplies the exact repository and permits its inspection, use authenticated **GET** calls or read-only UI. Example placeholders below are not runnable task instructions and were not executed:

```sh
gh api --method GET repos/OWNER/REPO
gh api --method GET 'repos/OWNER/REPO/rulesets?includes_parents=true' --paginate
gh api --method GET repos/OWNER/REPO/rules/branches/BRANCH --paginate
gh api --method GET repos/OWNER/REPO/branches/BRANCH/protection
gh api --method GET repos/OWNER/REPO/collaborators/REVIEWER/permission
gh api --method GET repos/OWNER/REPO/commits/EXACT_SHA/check-runs --paginate
gh api --method GET repos/OWNER/REPO/commits/EXACT_SHA/status
gh api --method GET repos/OWNER/REPO/pulls/PR_NUMBER/reviews --paginate
gh api --method GET repos/OWNER/REPO/environments --paginate
gh api --method GET repos/OWNER/REPO/actions/oidc/customization/sub
```

Record these distinct observations; a missing or forbidden response is unknown/blocked, not proof that the feature is absent:

| Check | Required evidence |
| --- | --- |
| Exact target / plan | Immutable repository and owner IDs, default branch, visibility, inspecting principal's permissions, and the actual owner's subscription/feature evidence. Never infer a paid plan from a private repository or from another account's plan |
| Effective main protection | Active inherited/repository rules plus branch protection: PR required, at least one eligible human approval, stale/latest-push review, resolved conversations, current required checks, no force-push/deletion/direct-write or administrator/agent bypass |
| Real reviewer | Actual identity, competence/non-author basis, repository eligibility/access, exact reviewed head SHA and decision. A username or CODEOWNERS entry alone is insufficient |
| Observed CI identities | N03 prepares `app-checks` and `kit-integrity`; N04 adds offline `proof-checks` without AWS credentials. These are proposed required contexts, not remote enforcement. Observe actual check names, GitHub App IDs, head SHAs, run URLs and logs. Record a successful final-candidate run and a deliberately failing controlled validation run with their **separate exact SHAs**; an old negative run does not verify a changed workflow. No check is configured required solely from a local name |
| Release environment / OIDC | Verify supported environment reviewers/branch restrictions and effective bypass controls. Inspect actual sanitized `aud`, `sub`, repository/owner IDs and environment/ref claims only from a separately authorized controlled workflow. `aud` must match `sts.amazonaws.com`; account-specific subject format may include immutable IDs. A customization GET response alone is not token-claim or AWS-trust proof |

Pushes, PR creation, workflow dispatch, reviewer invitations, repository/settings/secret changes and token-minting experiments are separate mutations; this read-only plan does none of them. Missing GitHub/reviewer/platform evidence remains pending even if local code checks pass. [GitHub effective rules API](https://docs.github.com/en/rest/repos/rules), [check runs API](https://docs.github.com/en/rest/checks/runs), [AWS OIDC guidance](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws).

## 7. Execution sequence and actual pass conditions

1. Finish offline validation and exact-revision human review. Resolve section 1, capture actual identity/region/quotas/features read-only, review effective IAM and network access, verify the exact image and repository revision, and calculate the complete cost plus cleanup allowance.
2. Obtain one concrete owner authorization binding account, region, resource inventory/revision, monetary ceiling/currency, duration, permitted model regions/calls, exposure, retention and cleanup actions. Creating a budget alert, if desired, belongs in that reviewed change; alerts are detection, not hard spending caps.
3. Produce and inspect the actual account-aware Terraform plan; no fabricated plan output. Stop on unexpected replacement/resource, identity/region mismatch, expanded access, unknown residual cost, unavailable quota or expired authority. Offline `validate` does not prove regional/account compatibility.
4. During the authorized window, apply only the reviewed proof state, bootstrap the bounded NodeClass/NodePool and managed Argo configuration, and observe real target-cluster registration/repository authentication. Verify an assigned Identity Center user can access the expected Argo role and an unassigned user cannot. AWS API login alone does not pass this check.
5. From the authorized private network, verify certificate/hostname chain without `--insecure`, HTTPS health payload and target health, Argo sync/health at the recorded commit and image digest, and actual node count/volumes/charges. Record failures rather than replacing them with a local response. If model smoke is separately authorized, capture bounded actual usage/error metadata for the selected route.
6. Export sanitized evidence and execute only the approved teardown/retention choices; record actual residual inventory and accountable owner. N04 cloud/model/GitHub gates stay pending wherever the real proof or authorization is missing. Continue only separately authorized independent local nodes.

## 8. Rollback, retention and teardown

For a failed health deployment, select the previously reviewed image/config revision in GitOps and verify reconciliation. For the first proof, there may be no known-good cloud image: stop and remove the disposable workload/resources under the authorized cleanup plan; do not claim a successful rollback. No database restore or business-data rollback is demonstrated by N04.

Proposed retention choices need owner approval: delete compute/network/capability at the proof deadline; CloudWatch logs 3 days; retain an existing ECR proof digest 7 days only if its owner agrees; sanitized local evidence through the later project acceptance/handover. State files stay private and outside published evidence. No S3 upload, long-term backup, snapshot or deletion of shared images/logs/SSO/ACM/network resources is implied. If retention is not approved, do not start a proof that requires a later deletion decision.

Cleanup order: record workload/resource IDs and evidence; remove/suspend the proof Application's reconciliation and delete its owned Ingress/workload deliberately; wait for ALB/listener/target group removal while controllers still operate; drain/remove proof NodePool/NodeClaims and verify managed instances/volumes; remove capability and its private endpoint; remove cluster, proof roles/access entries, NAT/EIP and VPC networking using their owning state; then handle the specifically approved log/image/evidence retention. Preserve shared prerequisites. Deletion propagation settings must be inspected: deleting Argo or the cluster alone is not proof that all application resources disappeared.

**Managed-resource visibility matters:** current AWS documentation says new Auto Mode instances and related EBS/ENIs can be hidden from ordinary EC2 list responses by default. They remain billable. Cross-check EKS NodeClaims/provider IDs, exact-ID lookups and supported managed-resource-inclusive APIs, then reconcile known IDs and billing inventory; do not change account-wide visibility settings as a shortcut. An empty default EC2 list cannot establish complete cleanup. [Auto Mode managed-resource visibility](https://docs.aws.amazon.com/eks/latest/userguide/automode-learn-instances.html).

Residual checklist: EKS/capability/Application, EC2/EBS/snapshots, ALB/target groups/ENIs, NAT/EIP/endpoints, logs, images, DNS/certificates, secrets/KMS keys, access entries/roles and state. Even with zero pods, the standard EKS fee alone is about **$73 per 730 hours**; retained 100-GB gp3 alone is **$9.60/month**, and one NAT plus its IPv4 alone is **$46.72 per 730 hours** before traffic. Record actual removal times and delayed billing observations; do not claim a zero bill immediately after deletion. No unattended cleanup schedule has been created.

## Prospective model-integration proof amendment, 2026-10-13

Use [ADR-0004](adr/0004-ai-integration-boundaries.md) for the new bounded component integration. Before declaring live compatibility, record exact Python/Pydantic, provider SDK, LangChain/provider-package and model/profile versions; resolve a reproducible lock and check dependencies. Prove native structured-output support or explicitly validated client parsing, safe malformed/unsupported responses, citation boundaries, timeout/cancellation/capped retry, usage and actual permitted processing route. A provider health response or deterministic fake answer proves none of these. Keep external tracing disabled; any later export requires separate destination/data/retention authority and redaction proof. Existing account, budget, identity and teardown gates still apply; no new service or paid call is authorized.

These are pending proof requirements. Historical candidate-model/price observations above retain their stated observation date and need revalidation at execution. The private project repository has since been created; effective feature/permission/reviewer enforcement remains a separate pending preflight, not implied by repository existence.

## Local authentication readiness

N08 prepares the Cognito adapter, server sessions and same-origin HTTPS runner described in [authentication](authentication.md). Actual user-pool/client/callback configuration and real login/logout proof are still outstanding. No cloud resource was created. A future public ingress must enforce admission/body timeouts, trusted proxy policy, exact callback origin, query-redacted access logs, restricted database role and TLS/secret delivery before exposure; the loopback runner is not an EKS readiness result.

## N21 infrastructure preparation, 2026-10-29

The main demonstration environment now has a separate [N21 infrastructure plan](cloud-infrastructure.md), [Terraform source](../infra/terraform/README.md), and [state bootstrap](../infra/state-bootstrap/README.md). The historical N04 proof inventory/rates/results above are unchanged. New dated estimates accompany the N21 source and do not approve spending. No account plan/apply or cloud application proof has occurred; account, budget, actual identity and release gates remain pending.
