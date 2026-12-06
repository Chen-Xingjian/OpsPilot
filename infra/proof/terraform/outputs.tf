output "bootstrap_values" {
  description = "Non-secret fields for the separately reviewed bootstrap Helm values; they do not deploy Kubernetes resources."
  value = {
    proofId                 = var.proof_id
    accountId               = var.account_id
    clusterArn              = aws_eks_cluster.proof.arn
    argocdCapabilityRoleArn = aws_iam_role.argocd.arn
    nodeRoleName            = aws_iam_role.node.name
    clusterSecurityGroup    = aws_eks_cluster.proof.vpc_config[0].cluster_security_group_id
    privateSubnetIds        = aws_subnet.private[*].id
    operatorPrivateCidrs    = sort(tolist(var.operator_private_cidrs))
  }
}

output "proof_inventory" {
  description = "Terraform and controller ownership must both be included in approved teardown."
  value = {
    cluster_name             = aws_eks_cluster.proof.name
    capability_name          = aws_eks_capability.argocd.capability_name
    capability_role_arn      = aws_iam_role.argocd.arn
    vpc_id                   = aws_vpc.proof.id
    nat_gateway_id           = aws_nat_gateway.proof.id
    eip_allocation_id        = aws_eip.nat.id
    private_endpoint_id      = aws_vpc_endpoint.argocd.id
    log_group                = aws_cloudwatch_log_group.control_plane.name
    controller_resources     = "ALB, target groups, managed nodes/volumes, ENIs/security groups: enumerate from live tags before teardown."
    deadline                 = var.expires_at
    budget_is_not_a_hard_cap = true
  }
}
