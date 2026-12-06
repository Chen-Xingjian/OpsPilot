locals {
  cluster_policy_names = toset([
    "AmazonEKSClusterPolicy",
    "AmazonEKSComputePolicy",
    "AmazonEKSBlockStoragePolicyV2",
    "AmazonEKSLoadBalancingPolicy",
    "AmazonEKSNetworkingPolicy",
  ])
  node_policy_names = toset([
    "AmazonEKSWorkerNodeMinimalPolicy",
    "AmazonEC2ContainerRegistryPullOnly",
  ])
}

resource "aws_iam_role" "cluster" {
  name = "${var.proof_id}-cluster"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Principal = { Service = "eks.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "cluster" {
  for_each   = local.cluster_policy_names
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:aws:iam::aws:policy/${each.value}"
}

resource "aws_iam_role" "node" {
  name = "${var.proof_id}-node"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = ["sts:AssumeRole"]
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "node" {
  for_each   = local.node_policy_names
  role       = aws_iam_role.node.name
  policy_arn = "arn:aws:iam::aws:policy/${each.value}"
}

resource "aws_cloudwatch_log_group" "control_plane" {
  name              = "/aws/eks/${var.proof_id}/cluster"
  retention_in_days = var.log_retention_days
}

resource "aws_eks_cluster" "proof" {
  name                          = var.proof_id
  role_arn                      = aws_iam_role.cluster.arn
  version                       = var.kubernetes_version
  bootstrap_self_managed_addons = false
  enabled_cluster_log_types     = ["api", "audit", "authenticator"]

  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = false
  }
  compute_config {
    enabled    = true
    node_pools = []
    # Custom NodeClass below uses its own node role and explicit access entry.
  }
  kubernetes_network_config {
    service_ipv4_cidr = "172.20.0.0/16"
    elastic_load_balancing { enabled = true }
  }
  storage_config {
    block_storage { enabled = true }
  }
  vpc_config {
    endpoint_private_access = true
    endpoint_public_access  = false
    subnet_ids              = aws_subnet.private[*].id
  }
  upgrade_policy { support_type = "STANDARD" }

  depends_on = [aws_iam_role_policy_attachment.cluster, aws_cloudwatch_log_group.control_plane]
}

resource "aws_vpc_security_group_ingress_rule" "operator_api" {
  for_each          = var.operator_private_cidrs
  security_group_id = aws_eks_cluster.proof.vpc_config[0].cluster_security_group_id
  cidr_ipv4         = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

resource "aws_eks_access_entry" "node" {
  cluster_name  = aws_eks_cluster.proof.name
  principal_arn = aws_iam_role.node.arn
  type          = "EC2"
  depends_on    = [aws_iam_role_policy_attachment.node]
}

resource "aws_eks_access_policy_association" "node" {
  cluster_name  = aws_eks_cluster.proof.name
  principal_arn = aws_eks_access_entry.node.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSAutoNodePolicy"
  access_scope { type = "cluster" }
}

resource "aws_eks_access_entry" "operator" {
  cluster_name  = aws_eks_cluster.proof.name
  principal_arn = var.operator_role_arn
  type          = "STANDARD"
}

resource "aws_eks_access_policy_association" "operator" {
  cluster_name  = aws_eks_cluster.proof.name
  principal_arn = aws_eks_access_entry.operator.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
  access_scope { type = "cluster" }
}

resource "aws_iam_role" "argocd" {
  name = "${var.proof_id}-argocd"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Principal = { Service = "capabilities.eks.amazonaws.com" }
    }]
  })
}

resource "aws_eks_capability" "argocd" {
  cluster_name              = aws_eks_cluster.proof.name
  capability_name           = "proof-argocd"
  type                      = "ARGOCD"
  role_arn                  = aws_iam_role.argocd.arn
  delete_propagation_policy = "RETAIN"
  configuration {
    argo_cd {
      namespace = "argocd"
      aws_idc {
        idc_instance_arn = var.identity_center_instance_arn
        idc_region       = var.identity_center_region
      }
      network_access { vpce_ids = [aws_vpc_endpoint.argocd.id] }
      rbac_role_mapping {
        role = "ADMIN"
        identity {
          type = var.argocd_admin_identity.type
          id   = var.argocd_admin_identity.id
        }
      }
    }
  }
}

# EKS creates the local capability access entry. Terraform owns only this
# explicit namespace-scoped policy association, not that service-owned entry.
resource "aws_eks_access_policy_association" "argocd" {
  cluster_name  = aws_eks_cluster.proof.name
  principal_arn = aws_iam_role.argocd.arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSEditPolicy"
  access_scope {
    type       = "namespace"
    namespaces = [local.namespace]
  }
  depends_on = [aws_eks_capability.argocd]
}
