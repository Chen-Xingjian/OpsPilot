# All identities below are synthetic mock fixtures, not observed owner claims.
mock_provider "aws" {
  mock_resource "aws_kms_key" {
    defaults = { arn = "arn:aws:kms:ap-southeast-1:111122223333:key/11111111-2222-3333-4444-555555555555" }
  }
  mock_resource "aws_route_table" {
    defaults = { route = [] }
  }
  override_during = plan
  mock_resource "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::111122223333:role/synthetic-mock-role" }
  }
  mock_resource "aws_eks_cluster" {
    defaults = {
      arn        = "arn:aws:eks:ap-southeast-1:111122223333:cluster/opspilot-demo-mock"
      vpc_config = { cluster_security_group_id = "sg-0123456789abcdef0" }
    }
  }
  mock_resource "aws_vpc_endpoint" {
    defaults = { id = "vpce-0123456789abcdef0" }
  }
}

override_resource {
  override_during = plan
  target          = aws_secretsmanager_secret.application["api"]
  values          = { arn = "arn:aws:secretsmanager:ap-southeast-1:111122223333:secret:opspilot-demo-mock/api-abcdef" }
}
override_resource {
  override_during = plan
  target          = aws_secretsmanager_secret.application["worker"]
  values          = { arn = "arn:aws:secretsmanager:ap-southeast-1:111122223333:secret:opspilot-demo-mock/worker-abcdef" }
}
override_resource {
  override_during = plan
  target          = aws_s3_bucket.documents
  values          = { arn = "arn:aws:s3:::opspilot-demo-mock-documents", id = "opspilot-demo-mock-documents" }
}
override_resource {
  override_during = plan
  target          = aws_ecr_repository.application["api"]
  values          = { arn = "arn:aws:ecr:ap-southeast-1:111122223333:repository/opspilot-demo-mock/api" }
}
override_resource {
  override_during = plan
  target          = aws_ecr_repository.application["web"]
  values          = { arn = "arn:aws:ecr:ap-southeast-1:111122223333:repository/opspilot-demo-mock/web" }
}

override_resource {
  override_during = plan
  target          = aws_subnet.private[0]
  values          = { id = "subnet-00000000000000001" }
}
override_resource {
  override_during = plan
  target          = aws_subnet.private[1]
  values          = { id = "subnet-00000000000000002" }
}
override_resource {
  override_during = plan
  target          = aws_subnet.public[0]
  values          = { id = "subnet-00000000000000003" }
}
override_resource {
  override_during = plan
  target          = aws_subnet.public[1]
  values          = { id = "subnet-00000000000000004" }
}
override_resource {
  override_during = plan
  target          = aws_subnet.database[0]
  values          = { id = "subnet-00000000000000005" }
}
override_resource {
  override_during = plan
  target          = aws_subnet.database[1]
  values          = { id = "subnet-00000000000000006" }
}
override_resource {
  override_during = plan
  target          = aws_security_group.nodes
  values          = { id = "sg-00000000000000001" }
}
override_resource {
  override_during = plan
  target          = aws_security_group.database
  values          = { id = "sg-00000000000000002" }
}
override_resource {
  override_during = plan
  target          = aws_security_group.alb
  values          = { id = "sg-00000000000000003" }
}

variables {
  account_id                   = "111122223333"
  deployment_id                = "opspilot-demo-mock"
  owner                        = "synthetic-test-owner"
  authorization_reference      = "MOCK_ONLY_NOT_AUTHORIZED"
  budget_usd                   = 40
  budget_alert_sns_topic_arn   = "arn:aws:sns:ap-southeast-1:111122223333:synthetic-budget-alerts"
  run_hours                    = 2
  expires_at                   = "2030-01-01T00:00:00Z"
  log_retention_days           = 3
  kubernetes_version           = "1.36"
  availability_zones           = ["ap-southeast-1a", "ap-southeast-1b"]
  operator_role_arn            = "arn:aws:iam::111122223333:role/mock-operator"
  operator_private_cidrs       = ["10.99.0.0/24"]
  node_https_egress_cidrs      = ["203.0.113.0/24"]
  identity_center_instance_arn = "arn:aws:sso:::instance/ssoins-0123456789abcdef"
  identity_center_region       = "ap-southeast-1"
  argocd_admin_identity        = { type = "SSO_GROUP", id = "11111111-2222-3333-4444-555555555555" }
  application_s3_prefixes      = { api_read = "synthetic/policies/", worker_read = "synthetic/policies/", worker_write = "synthetic/workflow-artifacts/" }
  alb_scheme                   = "internal"
  alb_client_cidrs             = ["10.99.0.0/24"]
  certificate_arn              = "arn:aws:acm:ap-southeast-1:111122223333:certificate/11111111-2222-3333-4444-555555555555"
  rds_engine_version           = "18.6"
  rds_instance_class           = "db.t4g.small"
  rds_storage_gib              = 20
  backup_retention_days        = 7
  object_retention_days        = 7
  secret_recovery_days         = 7
  final_snapshot_identifier    = "opspilot-demo-mock-final-test"
}


run "private_cluster_and_database_boundaries" {
  command = plan
  assert {
    condition     = aws_eks_cluster.main.vpc_config[0].endpoint_private_access && !aws_eks_cluster.main.vpc_config[0].endpoint_public_access && aws_eks_cluster.main.access_config[0].authentication_mode == "API" && !aws_eks_cluster.main.access_config[0].bootstrap_cluster_creator_admin_permissions
    error_message = "The cluster must have only a private endpoint and no implicit creator administrator."
  }
  assert {
    condition     = aws_eks_cluster.main.deletion_protection && aws_eks_cluster.main.compute_config[0].enabled && length(aws_eks_cluster.main.compute_config[0].node_pools) == 0 && !aws_eks_cluster.main.bootstrap_self_managed_addons
    error_message = "Protect the cluster and disable unbounded built-in pools and overlapping self-managed addons."
  }
  assert {
    condition     = alltrue([for subnet in concat(aws_subnet.private, aws_subnet.public, aws_subnet.database) : !subnet.map_public_ip_on_launch]) && length(aws_route_table.database.route) == 0 && toset(aws_db_subnet_group.main.subnet_ids) == toset(aws_subnet.database[*].id)
    error_message = "Database placement must remain isolated, without a NAT/Internet default route or public instance addressing."
  }
  assert {
    condition     = aws_vpc_security_group_ingress_rule.database_nodes.referenced_security_group_id == aws_security_group.nodes.id && aws_vpc_security_group_ingress_rule.database_nodes.from_port == 5432 && aws_vpc_security_group_ingress_rule.database_nodes.to_port == 5432 && aws_vpc_security_group_ingress_rule.database_nodes.cidr_ipv4 == null
    error_message = "PostgreSQL admission must use the designated node security group, not a public or VPC-wide CIDR."
  }
}
run "rds_data_and_log_retention" {
  command = plan
  assert {
    condition     = aws_db_instance.main.storage_encrypted && !aws_db_instance.main.publicly_accessible && aws_db_instance.main.manage_master_user_password && aws_db_instance.main.password == null && !aws_db_instance.main.multi_az && aws_db_instance.main.max_allocated_storage == 0
    error_message = "RDS must be private/encrypted with a managed administrator credential and the bounded single-AZ/storage forecast."
  }
  assert {
    condition     = aws_db_instance.main.deletion_protection && !aws_db_instance.main.skip_final_snapshot && !aws_db_instance.main.delete_automated_backups && aws_db_instance.main.final_snapshot_identifier == "opspilot-demo-mock-final-test" && aws_db_instance.main.backup_retention_period == 7
    error_message = "Deletion must retain the approved backup/final-snapshot safety boundaries."
  }
  assert {
    condition     = one(aws_db_parameter_group.main.parameter).name == "rds.force_ssl" && one(aws_db_parameter_group.main.parameter).value == "1" && aws_db_parameter_group.main.family == "postgres18" && aws_db_instance.main.engine_version == "18.6"
    error_message = "The prepared engine/parameter contract must require encrypted PostgreSQL connections."
  }
  assert {
    condition     = aws_cloudwatch_log_group.control_plane.retention_in_days == 3 && alltrue([for log in aws_cloudwatch_log_group.database : log.retention_in_days == 3]) && toset([for log in aws_cloudwatch_log_group.database : log.name]) == toset(["/aws/rds/instance/opspilot-demo-mock/postgresql", "/aws/rds/instance/opspilot-demo-mock/upgrade"])
    error_message = "Exported RDS and EKS logs must have explicit retention instead of indefinite auto-created log groups."
  }
}
run "private_object_and_image_retention" {
  command = plan
  assert {
    condition     = aws_s3_bucket_public_access_block.documents.block_public_acls && aws_s3_bucket_public_access_block.documents.block_public_policy && aws_s3_bucket_public_access_block.documents.ignore_public_acls && aws_s3_bucket_public_access_block.documents.restrict_public_buckets && aws_s3_bucket_versioning.documents.versioning_configuration[0].status == "Enabled" && !aws_s3_bucket.documents.force_destroy
    error_message = "Documents require versioning, all public-access blocks and non-destructive bucket removal."
  }
  assert {
    condition     = jsondecode(aws_s3_bucket_policy.documents.policy).Statement[0].Effect == "Deny" && jsondecode(aws_s3_bucket_policy.documents.policy).Statement[0].Condition.Bool["aws:SecureTransport"] == "false" && one(aws_s3_bucket_server_side_encryption_configuration.documents.rule).apply_server_side_encryption_by_default[0].sse_algorithm == "aws:kms" && one(aws_s3_bucket_server_side_encryption_configuration.documents.rule).apply_server_side_encryption_by_default[0].kms_master_key_id == aws_kms_key.documents.arn && !one(aws_s3_bucket_server_side_encryption_configuration.documents.rule).bucket_key_enabled
    error_message = "The bucket must reject insecure transport and encrypt new objects."
  }
  assert {
    condition     = one(aws_s3_bucket_lifecycle_configuration.documents.rule).filter[0].prefix == "synthetic/" && one(aws_s3_bucket_lifecycle_configuration.documents.rule).expiration[0].days == 7 && one(aws_s3_bucket_lifecycle_configuration.documents.rule).noncurrent_version_expiration[0].noncurrent_days == 7
    error_message = "Both current and prior synthetic object versions need the declared retention period."
  }
  assert {
    condition     = alltrue([for repository in aws_ecr_repository.application : repository.image_tag_mutability == "IMMUTABLE" && !repository.force_delete && repository.image_scanning_configuration[0].scan_on_push]) && alltrue([for policy in aws_ecr_lifecycle_policy.application : jsondecode(policy.policy).rules[0].selection.tagStatus == "untagged"])
    error_message = "Immutable release tags must remain available for rollback; cleanup applies only to untagged images."
  }
  assert {
    condition     = alltrue([for secret in aws_secretsmanager_secret.application : secret.recovery_window_in_days == 7]) && toset(keys(aws_secretsmanager_secret.application)) == toset(["api", "worker"])
    error_message = "Separate application credential metadata must preserve a recovery window."
  }
}
run "private_bootstrap_is_bounded_and_not_application" {
  command = plan
  assert {
    condition     = yamldecode(output.bootstrap_manifests["node-class"]).spec.role == aws_iam_role.node.name && toset([for subnet in yamldecode(output.bootstrap_manifests["node-class"]).spec.subnetSelectorTerms : subnet.id]) == toset(aws_subnet.private[*].id) && yamldecode(output.bootstrap_manifests["node-class"]).spec.securityGroupSelectorTerms == [{ id = aws_security_group.nodes.id }]
    error_message = "The custom node class must bind the intended role/private subnets/custom SG rather than the broad default cluster SG."
  }
  assert {
    condition     = !yamldecode(output.bootstrap_manifests["node-class"]).spec.advancedNetworking.associatePublicIPAddress && yamldecode(output.bootstrap_manifests["node-class"]).spec.ephemeralStorage.size == "20Gi" && yamldecode(output.bootstrap_manifests["node-class"]).spec.networkPolicy == "DefaultDeny"
    error_message = "Nodes must use the reviewed storage/private-address contract and require explicit future workload network policies."
  }
  assert {
    condition     = yamldecode(output.bootstrap_manifests["node-pool"]).spec.limits == { cpu = "2", memory = "8Gi" } && yamldecode(output.bootstrap_manifests["node-pool"]).spec.template.spec.requirements[0].values == ["m6i.large"] && yamldecode(output.bootstrap_manifests["node-pool"]).spec.template.spec.requirements[2].values == ["on-demand"] && yamldecode(output.bootstrap_manifests["node-pool"]).spec.template.spec.expireAfter == "2h"
    error_message = "Only the bounded on-demand demonstration node shape may be rendered; expiration is not automatic cost shutdown."
  }
  assert {
    condition     = toset([for manifest in values(output.bootstrap_manifests) : yamldecode(manifest).kind]) == toset(["Namespace", "NodeClass", "NodePool", "IngressClassParams", "IngressClass"]) && !output.verification_limits.application_cloud_ready && !output.verification_limits.local_mock_plan_is_account_plan
    error_message = "Bootstrap must not silently deploy workloads, secrets, applications or claim real account validation."
  }
}
run "internal_alb_scope" {
  command = plan
  assert {
    condition     = yamldecode(output.bootstrap_manifests["ingress-params"]).spec.scheme == "internal" && toset(yamldecode(output.bootstrap_manifests["ingress-params"]).spec.subnets.ids) == toset(aws_subnet.private[*].id) && yamldecode(output.bootstrap_manifests["ingress-params"]).spec.inboundCIDRs == ["10.99.0.0/24"] && yamldecode(output.bootstrap_manifests["ingress-params"]).spec.certificateARNs == [var.certificate_arn]
    error_message = "Internal ALB preparation must bind private subnets, explicit clients and the selected certificate."
  }
  assert {
    condition     = yamldecode(output.bootstrap_manifests["ingress-class"]).metadata.annotations["ingressclass.kubernetes.io/is-default-class"] == "false" && yamldecode(output.bootstrap_manifests["ingress-params"]).spec.namespaceSelector.matchLabels["opspilot.io/environment"] == var.deployment_id && alltrue([for rule in aws_vpc_security_group_ingress_rule.alb_https : rule.from_port == 443 && rule.to_port == 443])
    error_message = "Do not opt unrelated namespaces into this ingress class or prepare plaintext listener ingress."
  }
}
run "explicit_external_alb_scope" {
  command = plan
  variables {
    alb_scheme       = "internet-facing"
    alb_client_cidrs = ["203.0.113.0/24"]
  }
  assert {
    condition     = yamldecode(output.bootstrap_manifests["ingress-params"]).spec.scheme == "internet-facing" && toset(yamldecode(output.bootstrap_manifests["ingress-params"]).spec.subnets.ids) == toset(aws_subnet.public[*].id) && yamldecode(output.bootstrap_manifests["ingress-params"]).spec.inboundCIDRs == ["203.0.113.0/24"] && alltrue([for subnet in aws_subnet.public : subnet.tags["kubernetes.io/role/elb"] == "1"])
    error_message = "Explicit public exposure must select public ALB subnets while preserving narrowed client ingress."
  }
}
run "tagged_budget_is_alert_only" {
  command = plan
  assert {
    condition     = aws_budgets_budget.demonstration.account_id == "111122223333" && aws_budgets_budget.demonstration.time_unit == "MONTHLY" && aws_budgets_budget.demonstration.limit_amount == "40" && aws_budgets_budget.demonstration.limit_unit == "USD" && one(aws_budgets_budget.demonstration.cost_filter).name == "TagKeyValue" && toset(one(aws_budgets_budget.demonstration.cost_filter).values) == toset(["user:Environment$opspilot-demo-mock"])
    error_message = "The monthly budget must bind the exact account/environment rather than an unrelated cost scope."
  }
  assert {
    condition     = length(aws_budgets_budget.demonstration.notification) == 2 && alltrue([for alert in aws_budgets_budget.demonstration.notification : alert.subscriber_sns_topic_arns == toset([var.budget_alert_sns_topic_arn])]) && !output.verification_limits.budget_delivery_verified && !output.verification_limits.controller_resource_tag_coverage
    error_message = "Use only the explicit SNS destination and never infer delivery, Auto Mode tag coverage or a hard spend cap."
  }
}

run "reject_wrong_region" {
  command = plan
  variables { region = "us-east-1" }
  expect_failures = [var.region]
}

run "reject_zero_budget" {
  command = plan
  variables { budget_usd = 0 }
  expect_failures = [var.budget_usd]
}

run "reject_oversized_budget" {
  command = plan
  variables { budget_usd = 10001 }
  expect_failures = [var.budget_usd]
}

run "reject_excess_run_window" {
  command = plan
  variables { run_hours = 169 }
  expect_failures = [var.run_hours]
}

run "reject_fractional_run_window" {
  command = plan
  variables { run_hours = 1.5 }
  expect_failures = [var.run_hours]
}

run "reject_missing_owner" {
  command = plan
  variables { owner = "" }
  expect_failures = [var.owner]
}

run "reject_missing_authorization_reference" {
  command = plan
  variables { authorization_reference = "" }
  expect_failures = [var.authorization_reference]
}

run "reject_invalid_expiry" {
  command = plan
  variables { expires_at = "tomorrow" }
  expect_failures = [var.expires_at]
}

run "reject_indefinite_logs" {
  command = plan
  variables { log_retention_days = 0 }
  expect_failures = [var.log_retention_days]
}

run "reject_duplicate_zones" {
  command = plan
  variables { availability_zones = ["ap-southeast-1a", "ap-southeast-1a"] }
  expect_failures = [var.availability_zones]
}

run "reject_wide_operator_network" {
  command = plan
  variables { operator_private_cidrs = ["10.0.0.0/8"] }
  expect_failures = [var.operator_private_cidrs]
}

run "reject_empty_operator_network" {
  command = plan
  variables { operator_private_cidrs = [] }
  expect_failures = [var.operator_private_cidrs]
}

run "reject_open_alb" {
  command = plan
  variables { alb_client_cidrs = ["0.0.0.0/0"] }
  expect_failures = [var.alb_client_cidrs]
}

run "reject_public_clients_for_internal_alb" {
  command = plan
  variables { alb_client_cidrs = ["203.0.113.0/24"] }
  expect_failures = [var.alb_client_cidrs]
}

run "reject_other_certificate_account" {
  command = plan
  variables { certificate_arn = "arn:aws:acm:ap-southeast-1:444455556666:certificate/11111111-2222-3333-4444-555555555555" }
  expect_failures = [var.certificate_arn]
}

run "reject_unreviewed_engine" {
  command = plan
  variables { rds_engine_version = "18.5" }
  expect_failures = [var.rds_engine_version]
}

run "reject_unbounded_database_shape" {
  command = plan
  variables { rds_instance_class = "db.r6g.16xlarge" }
  expect_failures = [var.rds_instance_class]
}

run "reject_storage_cost_expansion" {
  command = plan
  variables { rds_storage_gib = 200 }
  expect_failures = [var.rds_storage_gib]
}

run "reject_no_backup_retention" {
  command = plan
  variables { backup_retention_days = 0 }
  expect_failures = [var.backup_retention_days]
}

run "reject_object_retention_expansion" {
  command = plan
  variables { object_retention_days = 365 }
  expect_failures = [var.object_retention_days]
}

run "reject_immediate_secret_delete" {
  command = plan
  variables { secret_recovery_days = 0 }
  expect_failures = [var.secret_recovery_days]
}

run "reject_unscoped_final_snapshot" {
  command = plan
  variables { final_snapshot_identifier = "another-environment-final-test" }
  expect_failures = [var.final_snapshot_identifier]
}

run "reject_cross_account_budget_destination" {
  command = plan
  variables { budget_alert_sns_topic_arn = "arn:aws:sns:ap-southeast-1:444455556666:synthetic-budget-alerts" }
  expect_failures = [var.budget_alert_sns_topic_arn]
}

run "destination_networks_are_explicit_and_document_key_is_protected" {
  command = plan
  assert {
    condition     = toset([for rule in aws_vpc_security_group_egress_rule.nodes_https : rule.cidr_ipv4]) == toset(["203.0.113.0/24"]) && alltrue([for rule in aws_vpc_security_group_egress_rule.nodes_https : rule.from_port == 443 && rule.to_port == 443 && rule.ip_protocol == "tcp"])
    error_message = "Node HTTPS must be confined to explicitly supplied destination networks, without global ingress/egress."
  }
  assert {
    condition     = aws_kms_key.documents.enable_key_rotation && aws_kms_key.documents.deletion_window_in_days == 30 && jsondecode(aws_kms_key.documents.policy).Statement[0].Principal.AWS == "arn:aws:iam::111122223333:root"
    error_message = "Document CMK must rotate, retain a deletion window and delegate IAM only to the selected account."
  }
}
run "reject_global_https_egress" {
  command = plan
  variables { node_https_egress_cidrs = ["0.0.0.0/0"] }
  expect_failures = [var.node_https_egress_cidrs]
}
run "reject_empty_https_egress" {
  command = plan
  variables { node_https_egress_cidrs = [] }
  expect_failures = [var.node_https_egress_cidrs]
}
run "reject_broad_https_egress" {
  command = plan
  variables { node_https_egress_cidrs = ["10.0.0.0/8"] }
  expect_failures = [var.node_https_egress_cidrs]
}
run "reject_ipv6_https_egress" {
  command = plan
  variables { node_https_egress_cidrs = ["::/0"] }
  expect_failures = [var.node_https_egress_cidrs]
}

run "upload_overrides_cannot_bypass_exact_document_key" {
  command = plan
  assert {
    condition = jsondecode(aws_s3_bucket_policy.documents.policy).Statement[1].Condition == {
      Null            = { "s3:x-amz-server-side-encryption" = "false" }
      StringNotEquals = { "s3:x-amz-server-side-encryption" = "aws:kms" }
      } && jsondecode(aws_s3_bucket_policy.documents.policy).Statement[2].Condition == {
      Null            = { "s3:x-amz-server-side-encryption-aws-kms-key-id" = "false" }
      StringNotEquals = { "s3:x-amz-server-side-encryption-aws-kms-key-id" = aws_kms_key.documents.arn }
    }
    error_message = "Explicit other algorithms/keys must be denied while omitted headers can use the bucket default."
  }
  assert {
    condition = jsondecode(aws_s3_bucket_policy.documents.policy).Statement[3].Condition == {
      Null         = { "s3:x-amz-server-side-encryption-aws-kms-key-id" = "true" }
      StringEquals = { "s3:x-amz-server-side-encryption" = "aws:kms" }
    } && jsondecode(aws_s3_bucket_policy.documents.policy).Statement[4].Condition.Null["s3:x-amz-server-side-encryption-customer-algorithm"] == "false" && alltrue([for statement in slice(jsondecode(aws_s3_bucket_policy.documents.policy).Statement, 1, 5) : statement.Effect == "Deny" && statement.Principal == "*" && statement.Action == "s3:PutObject" && statement.Resource == "arn:aws:s3:::opspilot-demo-mock-documents/*"])
    error_message = "An explicit KMS selection without its exact key, or a customer-provided encryption key, must not bypass the document key contract."
  }
}

run "reject_version_before_default_eks_encryption" {
  command = plan
  variables { kubernetes_version = "1.27" }
  expect_failures = [var.kubernetes_version]
}

run "cloud_tls_targets_have_only_explicit_alb_transport" {
  command = plan
  assert {
    condition = toset(keys(aws_vpc_security_group_egress_rule.alb_workloads)) == toset(["8000", "8443"]) && alltrue([
      for port, rule in aws_vpc_security_group_egress_rule.alb_workloads :
      rule.security_group_id == aws_security_group.alb.id &&
      rule.referenced_security_group_id == aws_security_group.nodes.id &&
      rule.from_port == tonumber(port) && rule.to_port == tonumber(port) &&
      rule.ip_protocol == "tcp" && rule.cidr_ipv4 == null && rule.cidr_ipv6 == null
    ])
    error_message = "ALB egress may reach only the two explicit TLS target ports on the application node group."
  }
  assert {
    condition = toset(keys(aws_vpc_security_group_ingress_rule.workloads_alb)) == toset(["8000", "8443"]) && alltrue([
      for port, rule in aws_vpc_security_group_ingress_rule.workloads_alb :
      rule.security_group_id == aws_security_group.nodes.id &&
      rule.referenced_security_group_id == aws_security_group.alb.id &&
      rule.from_port == tonumber(port) && rule.to_port == tonumber(port) &&
      rule.ip_protocol == "tcp" && rule.cidr_ipv4 == null && rule.cidr_ipv6 == null
    ])
    error_message = "Application target ingress must reference the ALB group, never arbitrary client networks or plaintext ports."
  }
}
