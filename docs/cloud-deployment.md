# Cloud deployment composition and GitOps contract

N22 prepares separate cloud workload and managed Argo CD configurations. These files do not provision an account, publish an image, apply a migration, authenticate a real user, or certify a cloud release. The existing `infra/helm/opspilot` chart and local ownership guards remain unchanged.

## Exact inputs and separate responsibilities

`infra/helm/opspilot-cloud` has deliberately incomplete defaults. Rendering fails until an exact reviewed account, deployment, domain, images, secret references, certificates and network ranges are provided. JSON schema rejects extra keys; template checks bind the image account, database endpoint, role-specific secret prefix, node pool, ingress class and trusted origin. The namespace is `opspilot`, matching the infrastructure and Pod Identity associations. The runtime database is `opspilot`, at the selected `opspilot-demo-*` RDS endpoint in Singapore.

Both image references require an ECR repository and `sha256:` registry manifest digest. The platform is `linux/amd64`; local ARM images cannot satisfy this contract. A syntactically valid digest does not prove that registry bytes, scanner outputs or build provenance match it. The separate release gate must bind those actual artifacts. The source commit identifies application image contents. The deployment commit identifies reviewed chart/configuration contents; it may differ because a commit cannot contain its own eventual hash.

API, worker and web use distinct service accounts. API and worker consume the separate Secrets Manager references through native Pod Identity. The chart neither inserts static AWS credentials nor creates a projected identity token; EKS performs its documented injection. The web has no identity association or egress allowance. Runtime credentials, RDS administrator access, migrations, fixture/index preparation and certificate provisioning remain separate operator-owned work. The workload chart creates no Secret, Job, database, storage claim, namespace or RBAC grant.

The API secret carries the separately privileged API and read-only analysis credentials; the worker secret carries its worker credentials. `python -m app.cloud` implements the trusted connection/identity contract. It rejects the old local-container profile, explicit database URLs and development identity. The current cloud composition selects the public Cognito PKCE client path; a confidential client or real model activation is not implicitly configured. The actual secret values, provider login, model access and schema provisioning still need authorized live proof. See [cloud runtime](cloud-runtime.md).

## Encrypted routing and bounded startup

The API listens on TLS port 8000; the cloud-only NGINX configuration listens on TLS port 8443. Mounting this configuration leaves the same web image's original local HTTP configuration intact. A single ALB Ingress routes `/api` to the API and `/` to static web content. It creates only an HTTPS listener, explicitly selects the prepared ingress class/security group and requests HTTPS target groups. The class supplies the certificate and client CIDRs. No duplicate load-balancer controller is installed. AWS documents Ingress annotations for Auto Mode, with [specific exclusions](https://docs.aws.amazon.com/eks/latest/userguide/auto-configure-alb.html), and [feature support through the cited controller version](https://docs.aws.amazon.com/eks/latest/userguide/auto-change.html).

The explicit security-group annotation and `manage-backend-security-group-rules=false` use the [controller's documented behavior](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/ingress/annotations/). The N22 Terraform rules in `infra/terraform/network.tf` allow only ALB-to-node TCP 8000/8443. Actual controller reconciliation and effective security-group behavior must still be inspected on the selected account. There is no silent controller authority to broaden these application backend rules.

Backend TLS encrypts the hop but does not provide ALB certificate-name/expiry verification: [ALB does not validate target certificates](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-target-groups.html). API and web certificates remain separately provisioned secrets. The API execution probe verifies its mounted certificate against `127.0.0.1`, requiring that subject alternative name. Kubernetes HTTP probes and ALB checks do not establish that same certificate validation. Certificate rotation requires a reviewed pod restart unless the server gains tested live reload.

Both ALB targets expose `/api/ready`; on the web it checks for the built index, while on the API it checks actual runtime dependencies. Web otherwise returns 404 for API paths and never proxies API traffic. Process liveness is separate from dependency readiness for the API/worker. The API execution probe has a 15-second network timeout and a 20-second Kubernetes command budget. Rootless processes use read-only roots, dropped capabilities, bounded resources and temporary volumes. Recreate rollout on a single replica deliberately allows interruption; no zero-downtime claim is made.

The ALB contract preserves the exact Host, removes forwarded client-IP headers, drops invalid headers and sets a 120-second idle timeout. The application terminates TLS directly and does not need to trust arbitrary forwarded scheme/host values. NGINX provides no reverse-proxy buffering. Actual stream duration, cancellation, reconnect, body limits and malformed-header behavior across ALB remain live test obligations, not results of Helm rendering.

## Network policy and platform prerequisites

The chart creates a default-deny policy and explicit allowances only. API/web ingress accepts approved private ALB subnet CIDRs on their exact ports. API/worker egress permits the chosen private DNS `/32` on UDP/TCP 53, private RDS CIDRs on TCP 5432, role-specific approved HTTPS CIDRs on TCP 443 and the EKS Pod Identity endpoint `169.254.170.23/32` on TCP 80. The endpoint and injected token contract follow [AWS Pod Identity documentation](https://docs.aws.amazon.com/eks/latest/userguide/pod-id-how-it-works.html). Generic metadata access is not permitted.

This is an IP/port allowlist, not a domain-name policy. Operators must derive and validate actual DNS/ALB/RDS/service addresses and reconcile destination changes before use. CIDRs must be `/16` or narrower, with stricter DNS and private-network checks. Private DNS resolution, NAT, route tables, security groups, other cluster policies and effective denial all need actual tests. No 0.0.0.0/0 fallback is generated. Storage/model destinations should be added only for a reviewed runtime feature needing them; they are not enabled just because infrastructure identities could allow them.

AWS requires the [Auto Mode network-policy controller](https://docs.aws.amazon.com/eks/latest/userguide/auto-net-pol.html) to be enabled. `infra/gitops/bootstrap/enable-network-policy.yaml` records the necessary `kube-system` configuration as a separately reviewed platform prerequisite. Merge the intended setting into the inspected current platform configuration; do not replace unrelated managed settings. The application's AppProject cannot apply this platform file. N21's NodeClass `DefaultDeny` alone is not proof that any policy was enforced.

## GitOps control plane

`infra/gitops/control` renders only an AppProject and Application in `argocd`, the primary capability namespace. It requires an exact GitHub repository URL, image source commit, deployment commit and Singapore EKS cluster ARN. The Application reads `infra/helm/opspilot-cloud` plus `infra/gitops/environments/demo.yaml` at the deployment commit. That environment file currently contains no selections and deliberately fails workload rendering. Fill it through the reviewed promotion change; keep secret values out of Git.

The project allows only the one repository, cluster and workload namespace, and the exact namespaced resource kinds used by the chart. It denies cluster resources, Secrets and RBAC writes. No `CreateNamespace`, automatic sync, pruning, destructive deletion finalizer or immediate sync operation is emitted. Native Argo resource permissions do not shrink broader managed-service IAM/discovery access; the account's actual authority still requires review. AWS requires explicit [target-cluster registration](https://docs.aws.amazon.com/eks/latest/userguide/argocd-register-clusters.html) using EKS ARNs and supports these [project restrictions](https://docs.aws.amazon.com/eks/latest/userguide/argocd-projects.html). An IAM Identity Center user needs actual managed Argo access; an ECR publisher role cannot deploy.

Private repository access, registered target, application/project bootstrap and effective sync permissions remain unconfigured. Once separately authorized, the operator creates the control objects and performs a reviewed sync; records must bind the desired deployment commit, image source commit, actual registry digests, observed sync/health, business tests and any failure. A rollback changes reviewed desired configuration to a compatible previously approved candidate; it does not erase or downgrade database state automatically. [AWS application operations](https://docs.aws.amazon.com/eks/latest/userguide/argocd-create-application.html) describe observation and revision selection; no operation from that guide ran here.

## Local verification

Run the meaningful rendering/negative tests from the project root:

```bash
source scripts/env.sh
uv run --locked pytest -q tests/tooling/test_n22_cloud_manifests.py
```

These use synthetic identifiers and the project-local Helm binary; they contact no cluster, repository, registry or cloud account. An integration check feeds rendered configuration into the actual cloud runtime validator. Tests cover incomplete defaults, wrong architecture/source/digest/account/role/host, unsafe networks, forbidden secret/bootstrap options, identity separation, routing/probes and GitOps resource boundaries. A rendered Kubernetes object is not schema validation against the live installed CRDs or observed policy enforcement. External gates remain due before any deployment.


## N24 opt-in composition settings

The cloud chart now passes `release.sourceCommit` as `OPSPILOT_CLOUD_SOURCE_COMMIT`. `telemetry.enabled` defaults false and enables only bounded process-local redacted records; it is not CloudWatch delivery. `model.enabled` defaults false. When true, the API alone receives `model.modelId`, `approvedDestinationRegions`, `authorizationReference`, `budgetUsd`, `estimatedCallUsd` and `maxCalls` as the validated cloud model variables in the [runtime contract](cloud-runtime.md). The worker receives only a false model switch. Missing, extra, malformed or stale activation choices must not be interpreted as paid-call authority. Helm rendering is offline configuration proof, not a deployment.

Keep both switches disabled in unapproved targets. A future reviewed activation still needs exact account and real Cognito identities, compatible database roles/data, model profile access, narrow API-only Bedrock permissions and approved endpoint destinations. No IAM model policy or network CIDRs are broadened by this increment. The existing network policy does not discover Bedrock/Cognito/JWKS addresses. Explicitly verify the selected profile destinations at runtime; a provider profile changing beyond the approved set is a refusal, not permission to expand geography.

The model's reservations are per process and reset on restart; include replica count and lifecycle in the approved workload/cost plan. Current image vulnerabilities, trusted remote publication/review gaps and actual telemetry delivery remain release blockers. Use [the candidate protocol](cloud-candidate.md) to organize ten business outcomes on one exact candidate; local JSON consistency and a healthy readiness endpoint cannot pass the real-cloud gate.
