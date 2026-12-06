# N21 Singapore cost, retention and shutdown model

Researched2026-10-29. Currency: USD, before taxes. This is a forecast for local preparation, not an approved budget, quotation, account bill or spending authority. The actual account, operator role, environment target, total ceiling, model allowance, execution window and retention decisions remain pending. No cloud resource or paid model call was created by this work. Reprice the exact approved inventory before execution. See the [infrastructure plan](../../docs/cloud-infrastructure.md) and [identity boundaries](IDENTITY.md).

## Inventory and assumptions

| Item | Forecast quantity and boundary |
|---|---|
| EKS control plane | One standard-support cluster; no provisioned control-plane tier or extended-support version. |
| Nodes | One Linux/amd64 On-Demand m6i.large with Auto Mode management. NodePool limits are2CPU/8Gi, eventually enforced; they neither reserve one permanent node nor cap billing. Replacement may overlap. |
| Node storage | The actual NodeClass template configures20Gi ephemeral storage at3000IOPS/125MiB/s. Managed OS volume size and actual complete volume inventory are unverified and additional. An earlier research example used80Gi as a general allowance; it is not the configured size or a verified total. |
| Managed Argo CD | One capability and one hypothetical Application. N21 creates the capability source; it deploys no Application. Count actual applications separately. |
| RDS PostgreSQL | One Single-AZ db.t4g.small, engine18.6,20GiB encrypted gp3; no storage autoscaling. Engine/class availability remains an account preflight. Single-AZ is not a high-availability claim. |
| Network | One zonal NAT gateway with one public IPv4, one Argo interface endpoint in two AZs, and one S3 gateway endpoint. Private operator connectivity is an existing dependency, not provided by this stack. Node HTTPS destinations must be explicitly selected IPv4 CIDRs with /16 or narrower prefixes; no working service-IP set or DNS allowlist is assumed. |
| Future application ingress | One ALB and one average load-balancer capacity unit(LCU), with two public IPv4 addresses if internet-facing is selected. N21 creates no ALB; actual controller-created addresses/capacity may exceed this illustrative quantity. An internal ALB removes these two public addresses, not its ALB/LCU charges. |
| Storage and secrets | One document bucket, one separate state bucket, two ECR repositories, two application secret records plus one RDS-managed administrator secret. Repository count alone does not determine storage cost. Application records initially contain no credential value. |
| Encryption | Two customer-managed KMS keys: one for state and one for synthetic documents. RDS/ECR/Secrets retain their selected AWS-managed encryption choices. Document bucket keys are disabled to preserve object-prefix KMS contexts, so do not assume bucket-key request savings. Key rotations/extra key versions can add charges. |
| Logs | EKS control-plane and RDS PostgreSQL/upgrade groups with explicit selected retention. Application log shipping/metrics/alarms are not implicitly provided or priced. |
| Identity, models and DNS | Real Cognito configuration/usage, model/embedding route and token volume, domain and DNS, private operator route and optional private runner are unselected. They are pending costs, not zero-cost assumptions. |

The source permits a demonstration run window up to168hours. The730-hour comparison below shows a month-sized exposure if resources are left running; it does not authorize a730-hour run. Node expiry can trigger replacement. Expiry tags and budget alerts do not tear down infrastructure.

## Current public rates

AWS's public, unauthenticated Singapore catalogs and pricing-page feeds were read on2026-10-29. No credits, reservations, savings plans, discounts or free-tier allocations are subtracted. Account-wide allowances may already be used by other workloads. Catalog units and first-tier boundaries govern; the decimal prices below are not rounded before calculation.

| Compute and database charge | USD rate |
|---|---:|
| Standard EKS cluster |0.10/cluster-hour|
| m6i.large Linux shared On-Demand |0.12/node-hour|
| Auto Mode m6i.large management, additional to EC2 |0.01440/node-hour|
| Configured node gp3 storage |0.096/GB-month|
| Argo capability |0.03642/capability-hour|
| Argo Application |0.001803/application-hour|
| PostgreSQL db.t4g.small Single-AZ instance |0.051/instance-hour|
| RDS gp3 provisioned storage |0.138/GB-month|
| Chargeable RDS backup beyond applicable allocation |0.095/GB-month|
| RDS extra provisioned gp3 IOPS / throughput |0.024/IOPS-month;0.096/MiBps-month|
| T4g surplus CPU credits |0.075/vCPU-hour|

Sources: [EKS catalog](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEKS/current/ap-southeast-1/index.json), [EC2 Linux feed](https://b0.p.awsstatic.com/pricing/2.0/meteredUnitMaps/ec2/USD/current/ec2-ondemand-without-sec-sel/Asia%20Pacific%20(Singapore)/Linux/index.json), [EBS feed](https://b0.p.awsstatic.com/pricing/2.0/meteredUnitMaps/ec2/USD/current/ebs.json), [RDS catalog](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonRDS/current/ap-southeast-1/index.json), [RDS CPU-credit/billing explanation](https://aws.amazon.com/rds/postgresql/pricing/). The RDS instance line uses InstanceUsage, not the separately listed unused capacity-reservation product. Extra storage performance is charged only when applicable to the actual configuration.

| Network charge | USD rate |
|---|---:|
| ALB |0.0252/ALB-hour|
| ALB capacity |0.008/LCU-hour|
| Zonal NAT |0.059/gateway-hour +0.059/GB processed|
| Public IPv4, in use or idle |0.005/address-hour|
| Interface endpoint |0.013/endpoint-AZ-hour +0.01/GB at first processing tier|
| Applicable regional transfer |0.01/GB per charged side|
| Internet data out, first10TB beyond applicable shared allowance |0.12/GB|

Sources: [ALB catalog](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AWSELB/current/ap-southeast-1/index.json), [NAT feed](https://b0.p.awsstatic.com/pricing/2.0/meteredUnitMaps/ec2/USD/current/natgateway.json), [VPC catalog](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonVPC/current/ap-southeast-1/index.json), [data-transfer catalog](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AWSDataTransfer/current/ap-southeast-1/index.json). Select actual traffic paths: separate zero-rate regional products do not erase chargeable paths. Traffic can incur both processing and transfer charges. The S3 gateway endpoint has no hourly/processing endpoint charge; S3 requests/storage and applicable transfer still count. [VPC pricing](https://aws.amazon.com/vpc/pricing/).

| Storage, secrets, logging and identity charge | USD rate |
|---|---:|
| S3 Standard first50TB |0.025/GB-month|
| S3 PUT/COPY/POST/LIST / GET and other requests |0.005/1000;0.0004/1000|
| ECR private storage |0.10/GB-month|
| Secrets Manager records / API requests |0.40/secret-month;0.05/10000requests|
| Customer-managed KMS key version / symmetric requests |1.00/key-version-month;0.03/10000requests|
| Standard CloudWatch logs ingest / storage / Insights scan |0.70/GB;0.03/GB-month;0.007/GB scanned|
| Cognito Essentials direct-user MAU before allowance |0.015/monthly active user|
| Cognito Lite direct-user first billed tier before allowance |0.0055/monthly active user|

Sources: [S3](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonS3/current/ap-southeast-1/index.json), [ECR](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonECR/current/ap-southeast-1/index.json), [Secrets Manager](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AWSSecretsManager/current/ap-southeast-1/index.json), [KMS](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/awskms/current/ap-southeast-1/index.json), [CloudWatch](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonCloudWatch/current/ap-southeast-1/index.json), [Cognito](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonCognito/current/ap-southeast-1/index.json). MAU means monthly active user, not login count. Shared allowances, federated users, M2M tokens, SMS/email, higher request quotas and selected tier need a separate account calculation. [Cognito pricing rules](https://aws.amazon.com/cognito/pricing/).

A Route53 hosted zone among the first25 is USD0.50/month and is not prorated. Standard first-billion DNS queries are USD0.40/million; eligible ALB alias queries have no query charge. Domain registration is TLD-specific and unselected. Non-exportable public ACM certificates used with integrated AWS services have no certificate fee; domain ownership/validation, optional exportable certificates or Private CA remain separate. [Route53 prices](https://aws.amazon.com/route53/pricing/), [ACM prices](https://aws.amazon.com/certificate-manager/pricing/).

## Reproducible priced baseline

Use decimal arithmetic and a730-hour month convention for comparison. Actual billing uses each service's own minimums/proration rules and actual elapsed retention. All quantities here are illustrative and unapproved.

```text
Hourly base = 0.10 +0.12 +0.01440 +0.03642 +0.001803
            +0.051 +0.0252 +0.008 +0.059 +3*0.005 +2*0.013
            = 0.456823 USD/hour

Monthly selected storage/secrets/key = 20*0.096 +20*0.138 +3*0.40 +2*1.00
                                    = 7.88 USD/month

Priced baseline(H) = H*0.456823 +(H/730)*7.88
```

| Comparison window | Configured20Gi node-storage priced baseline | 80Gi storage-only alternate with the same2keys | Difference |
|---|---:|---:|---:|
|6hours|2.805705|2.853048|0.047342|
|24hours|11.222820|11.412190|0.189370|
|730hours|341.360790|347.120790|5.760000|

Both columns use two current customer-managed keys and omit the managed OS volume. The earlier research JSON preserves its then-current one-key/80Gi assumption; its older subtotal is not the final configuration subtotal. The80Gi column substitutes80Gi for20Gi; it does not add an80Gi OS disk or claim total volume size. With actual additional OS provisioned storage `G` GB, add approximately `G*0.096*H/730` only if gp3 is the actual billed type. Additional nodes require their EC2, Auto Mode and complete volume-hours too. Actual node/volume inventories take precedence over these assumptions.

A separate small usage illustration, with no free-tier deduction:

```text
1GB NAT processing +1GB interface processing +1GB internet out
+1 chargeable-side GB regional transfer +0.1GB log ingestion
+1GB log scanning +1000 Secrets API requests +1000 KMS requests
+1000 S3 PUT/LIST +1000 S3 GET
= 0.059+0.01+0.12+0.01+0.07+0.007+0.005+0.003+0.005+0.0004
= 0.2894 USD
```

This additive usage example is neither a predicted traffic topology nor a complete usage allowance. Avoid double-counting or omitting path-specific charges. Stored objects/images/logs, backups and post-shutdown retention remain additional.

## Items that must be resolved before a complete budget

- Actual managed OS volume size/type, replacement overlap, ALB capacity/address count and runtime durations.
- Documents and every state-object version, requests and encryption calls; image sizes, tagged release retention and any enhanced vulnerability scanning.
- RDS CPU bursts, chargeable automated backups, retained final/manual snapshots, stopped-instance storage and any isolated restore test.
- NAT/endpoint processing, cross-AZ placement, internet egress, private operator VPN/network or runner, DNS, domain and optional certificate products.
- Control-plane/database/application logging, queries, custom metrics, alarms, tracing/monitoring addons and notification delivery.
- Selected Cognito tier/users/federation/M2M/SMS/email, and model generation/embedding/evaluation/retries with exact permitted processing regions. No model is priced at zero by omission. [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/).
- State/secret/KMS/image/log/data retention after compute shutdown; taxes, billing currency and a dated exchange rate if the owner wants a non-USD ceiling.

The current Environment-filtered budget can omit untagged controller-created nodes/volumes/ALB/interfaces, separate state-bootstrap resources and shared services. Resource tags are not automatically active billing allocation tags; activation and cost attribution must be verified. The existing SNS topic's publish policy and confirmed subscribers/delivery remain pending. Add account-wide/untagged monitoring and reconcile actual charges; alerts have latency and do not prevent overspend. No budget hard-stop, automatic cleanup or confirmed notification is implemented.

## Retention and cost closure

RDS deletion protection and Terraform prevent_destroy, S3 non-force deletion, final snapshots and secret recovery windows deliberately retain recovery choices. They require a reviewed teardown decision. Node expiration does not remove EKS, Argo, NAT, endpoints, databases or retained storage. Remove Ingress while its controller exists and inventory every managed ALB/address/interface/node/volume; then remove the remaining owned resources in dependency order. State history and encryption keys stay recoverable until all managed/retained assets are reconciled. Do not force-delete evidence or recovery data to make a cost report look clean.

After authorized teardown, check both ordinary and managed-resource visibility, retained snapshots/objects/images/logs/secrets/keys, address/endpoints and delayed billing. Record residual resources with owner, retain-until and continuing rate. Actual zero residual resources does not prove a zero delayed bill. Full procedure: [infrastructure retention and teardown](../../docs/cloud-infrastructure.md#retention-rollback-and-teardown).
