output "application_identity" {
  description = "Planned role and service-account binding; not evidence of effective AWS access or application integration."
  value = { for name, role in local.workload_roles : name => {
    role_arn               = role.arn
    namespace              = local.namespace
    service_account        = "opspilot-${name}"
    application_secret_arn = aws_secretsmanager_secret.application[name].arn
  } }
}

output "github_image_push_role_arn" {
  description = "Null until exact observed GitHub claims are supplied. This role has no Terraform or deployment authority."
  value       = try(aws_iam_role.github_image_push["publisher"].arn, null)
}

output "argocd_identity" {
  description = "Planned managed Argo identity; Identity Center membership and private connectivity still require actual verification."
  value = {
    capability_role_arn          = aws_iam_role.argocd.arn
    identity_center_instance_arn = var.identity_center_instance_arn
    namespace                    = local.namespace
    private_endpoint_id          = aws_vpc_endpoint.argocd.id
  }
}
