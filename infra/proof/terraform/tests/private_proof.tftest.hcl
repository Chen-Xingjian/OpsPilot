# Mock provider only: synthetic identities below never contact or authorize AWS.
mock_provider "aws" {
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::111122223333:role/mock-proof-role" }
  }
  mock_resource "aws_eks_cluster" {
    defaults = {
      arn        = "arn:aws:eks:ap-southeast-1:111122223333:cluster/opspilot-proof-mock"
      vpc_config = [{ cluster_security_group_id = "sg-0123456789abcdef0" }]
    }
  }
}

variables {
  account_id                   = "111122223333"
  proof_id                     = "opspilot-proof-mock"
  owner                        = "synthetic-test-owner"
  authorization_reference      = "MOCK_ONLY_NOT_AUTHORIZED"
  budget_usd                   = 10
  proof_hours                  = 2
  expires_at                   = "2030-01-01T00:00:00Z"
  log_retention_days           = 3
  kubernetes_version           = "1.35"
  availability_zones           = ["ap-southeast-1a", "ap-southeast-1b"]
  operator_role_arn            = "arn:aws:iam::111122223333:role/mock-proof-operator"
  operator_private_cidrs       = ["10.99.0.0/24"]
  identity_center_instance_arn = "arn:aws:sso:::instance/ssoins-0123456789abcdef"
  identity_center_region       = "ap-southeast-1"
  argocd_admin_identity = {
    type = "SSO_GROUP"
    id   = "11111111-2222-3333-4444-555555555555"
  }
}

run "private_boundaries" {
  command = plan
  assert {
    condition     = aws_eks_cluster.proof.vpc_config[0].endpoint_private_access && !aws_eks_cluster.proof.vpc_config[0].endpoint_public_access
    error_message = "The cluster must not expose a public API endpoint."
  }
  assert {
    condition     = alltrue([for subnet in aws_subnet.private : !subnet.map_public_ip_on_launch]) && !aws_subnet.nat.map_public_ip_on_launch
    error_message = "No subnet may automatically assign a public node address."
  }
  assert {
    condition     = length(aws_eks_cluster.proof.compute_config[0].node_pools) == 0
    error_message = "Built-in unbounded instance selection must remain disabled."
  }
  assert {
    condition     = aws_eks_capability.argocd.configuration[0].argo_cd[0].network_access[0].vpce_ids != null
    error_message = "Managed Argo must use the private capability endpoint."
  }
  assert {
    condition     = aws_eks_access_policy_association.argocd.access_scope[0].type == "namespace" && contains(aws_eks_access_policy_association.argocd.access_scope[0].namespaces, "opspilot-proof")
    error_message = "Argo workload access must remain scoped to the proof namespace."
  }
  assert {
    condition     = !aws_eks_cluster.proof.access_config[0].bootstrap_cluster_creator_admin_permissions
    error_message = "Do not silently retain creator administrator access."
  }
  assert {
    condition     = aws_eks_capability.argocd.delete_propagation_policy == "RETAIN"
    error_message = "Capability deletion must not be confused with workload cleanup."
  }
  assert {
    condition     = aws_vpc_endpoint.argocd.service_name == "com.amazonaws.ap-southeast-1.eks-capabilities" && aws_vpc_endpoint.argocd.vpc_endpoint_type == "Interface"
    error_message = "Private Argo access must use the Singapore capability interface endpoint."
  }
  assert {
    condition     = contains(local.cluster_policy_names, "AmazonEKSBlockStoragePolicyV2") && !contains(local.cluster_policy_names, "AmazonEKSBlockStoragePolicy")
    error_message = "Use the constrained current block storage policy."
  }
  assert {
    condition     = aws_eks_access_entry.node.type == "EC2" && aws_eks_access_policy_association.node.policy_arn == "arn:aws:eks::aws:cluster-access-policy/AmazonEKSAutoNodePolicy"
    error_message = "Custom Auto Mode nodes need their separate access entry and policy."
  }
}

run "reject_region_drift" {
  command = plan
  variables { region = "us-east-1" }
  expect_failures = [var.region]
}

run "reject_open_operator_network" {
  command = plan
  variables { operator_private_cidrs = ["0.0.0.0/0"] }
  expect_failures = [var.operator_private_cidrs]
}

run "reject_missing_budget" {
  command = plan
  variables { budget_usd = 0 }
  expect_failures = [var.budget_usd]
}

run "reject_long_proof_window" {
  command = plan
  variables { proof_hours = 25 }
  expect_failures = [var.proof_hours]
}

run "reject_cross_account_operator" {
  command = plan
  variables { operator_role_arn = "arn:aws:iam::444455556666:role/other-operator" }
  expect_failures = [var.operator_role_arn]
}

run "accept_account_identity_center_instance" {
  command = plan
  variables { identity_center_instance_arn = "arn:aws:sso:::instance/ins-0123456789abcdef" }
}

run "reject_cross_region_account_identity_center" {
  command = plan
  variables {
    identity_center_instance_arn = "arn:aws:sso:::instance/ins-0123456789abcdef"
    identity_center_region       = "us-east-1"
  }
  expect_failures = [var.identity_center_region]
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

run "reject_malformed_deadline" {
  command = plan
  variables { expires_at = "later" }
  expect_failures = [var.expires_at]
}

run "reject_invalid_private_network" {
  command = plan
  variables { operator_private_cidrs = ["10.999.0.0/24"] }
  expect_failures = [var.operator_private_cidrs]
}
