locals {
  bootstrap_bindings = {
    deployment_id          = local.name
    namespace              = local.namespace
    kubernetes_version     = var.kubernetes_version
    node_role_name         = aws_iam_role.node.name
    private_subnet_ids     = aws_subnet.private[*].id
    node_security_group_id = aws_security_group.nodes.id
    run_hours              = var.run_hours
    alb_scheme             = var.alb_scheme
    alb_subnet_ids         = var.alb_scheme == "internal" ? aws_subnet.private[*].id : aws_subnet.public[*].id
    alb_client_cidrs       = var.alb_client_cidrs
    certificate_arn        = var.certificate_arn
  }
  bootstrap_manifests = {
    for name in ["namespace", "node-class", "node-pool", "ingress-params", "ingress-class"] :
    name => templatefile("${path.module}/bootstrap/${name}.yaml.tftpl", local.bootstrap_bindings)
  }
}

output "cluster" {
  description = "Private cluster metadata; outputs do not establish API connectivity or authorization."
  value = {
    name     = aws_eks_cluster.main.name
    arn      = aws_eks_cluster.main.arn
    endpoint = aws_eks_cluster.main.endpoint
  }
}
output "database" {
  description = "Private database metadata only. Actual vector/btree_gist availability, TLS verification and runtime grants remain unproven."
  value = {
    identifier              = aws_db_instance.main.identifier
    address                 = aws_db_instance.main.address
    port                    = aws_db_instance.main.port
    engine_version          = var.rds_engine_version
    expected_pgvector       = "0.8.2"
    application_credentials = "separate_unpopulated_secrets"
  }
}
output "application_resources" {
  value = {
    document_bucket      = aws_s3_bucket.documents.id
    document_kms_key_arn = aws_kms_key.documents.arn
    repositories         = { for name, repository in aws_ecr_repository.application : name => repository.repository_url }
    secret_arns          = { for name, secret in aws_secretsmanager_secret.application : name => secret.arn }
  }
}
output "bootstrap_manifests" {
  description = "Review-only operator-owned manifests, outside Terraform state. No apply command, workload, secret, Argo Application or real ALB is included."
  value       = local.bootstrap_manifests
}
output "prepared_alb_security_group_id" {
  description = "Prepared HTTPS ingress boundary, not attached to an ALB. The future workload Ingress/backend routing and explicit SG attachment require review."
  value       = aws_security_group.alb.id
}
output "verification_limits" {
  value = {
    application_cloud_ready          = false
    rds_extensions_verified          = false
    private_connectivity_verified    = false
    live_identity_verified           = false
    budget_delivery_verified         = false
    controller_resource_tag_coverage = false
    local_mock_plan_is_account_plan  = false
    pending = [
      "Explicit account, budget, retention, network and identity approval.",
      "Account-supported engine/minor/AZ, approved HTTPS destination CIDRs and private operator connectivity.",
      "Separate cloud runtime replacing neither N20 guards nor synthetic seeded sessions.",
      "TLS host verification, RDS extension SQL and restricted runtime grants.",
      "Actual enforcement of cloud workload network policies and HTTPS ingress/backend routing.",
      "Actual ALB listener/backend/SG behavior, certificate ownership and DNS.",
      "Activated Environment cost tag, existing SNS policy/subscribers, delivery and untagged/shared-cost monitoring.",
      "Image vulnerability release blockers and genuine independent review."
    ]
  }
}
