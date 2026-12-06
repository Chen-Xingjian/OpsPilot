locals {
  identity_cluster_arn = "arn:aws:eks:${var.region}:${var.account_id}:cluster/${local.name}"
  cluster_policy_names = toset([
    "AmazonEKSClusterPolicy", "AmazonEKSComputePolicy", "AmazonEKSBlockStoragePolicyV2",
    "AmazonEKSLoadBalancingPolicy", "AmazonEKSNetworkingPolicy",
  ])
  node_policy_names = toset(["AmazonEKSWorkerNodeMinimalPolicy", "AmazonEC2ContainerRegistryPullOnly"])
  workload_roles    = { api = aws_iam_role.api, worker = aws_iam_role.worker }
  workload_read_prefixes = {
    api    = var.application_s3_prefixes.api_read
    worker = var.application_s3_prefixes.worker_read
  }
  pod_trust = { for name in ["api", "worker"] : name => jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Condition = { StringEquals = {
        "aws:RequestTag/eks-cluster-arn"            = local.identity_cluster_arn
        "aws:RequestTag/kubernetes-namespace"       = local.namespace
        "aws:RequestTag/kubernetes-service-account" = "opspilot-${name}"
      } }
    }]
  }) }
  github_binding = var.github_oidc == null ? {} : { publisher = var.github_oidc }
}

resource "aws_iam_role" "cluster" {
  name = "${local.name}-cluster"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Condition = {
        ArnEquals    = { "aws:SourceArn" = local.identity_cluster_arn }
        StringEquals = { "aws:SourceAccount" = var.account_id }
      }
    }]
  })
  tags = local.tags
}

resource "aws_iam_role_policy_attachment" "cluster" {
  for_each   = local.cluster_policy_names
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:aws:iam::aws:policy/${each.value}"
}

resource "aws_iam_role" "node" {
  name = "${local.name}-node"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
  tags = local.tags
}

resource "aws_iam_role_policy_attachment" "node" {
  for_each   = local.node_policy_names
  role       = aws_iam_role.node.name
  policy_arn = "arn:aws:iam::aws:policy/${each.value}"
}

resource "aws_eks_access_entry" "node" {
  cluster_name  = aws_eks_cluster.main.name
  principal_arn = aws_iam_role.node.arn
  type          = "EC2"
  depends_on    = [aws_iam_role_policy_attachment.node]
  tags          = local.tags
}

resource "aws_eks_access_policy_association" "node" {
  cluster_name  = aws_eks_cluster.main.name
  principal_arn = aws_eks_access_entry.node.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSAutoNodePolicy"
  access_scope { type = "cluster" }
}

resource "aws_eks_access_entry" "operator" {
  cluster_name  = aws_eks_cluster.main.name
  principal_arn = var.operator_role_arn
  type          = "STANDARD"
  tags          = local.tags
}

# Explicit human-operated bootstrap/cleanup authority; never attached to GitHub.
resource "aws_eks_access_policy_association" "operator" {
  cluster_name  = aws_eks_cluster.main.name
  principal_arn = aws_eks_access_entry.operator.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
  access_scope { type = "cluster" }
}

resource "aws_iam_role" "argocd" {
  name = "${local.name}-argocd"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "capabilities.eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
    }]
  })
  tags = local.tags
}

resource "aws_eks_capability" "argocd" {
  cluster_name              = aws_eks_cluster.main.name
  capability_name           = "opspilot-argocd"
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
  tags = local.tags
}

# EKS creates the capability's local access entry. Do not duplicate ownership.
resource "aws_eks_access_policy_association" "argocd" {
  cluster_name  = aws_eks_cluster.main.name
  principal_arn = aws_iam_role.argocd.arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSEditPolicy"
  access_scope {
    type       = "namespace"
    namespaces = [local.namespace]
  }
  depends_on = [aws_eks_capability.argocd]
}

resource "aws_iam_role" "api" {
  name                 = "${local.name}-api"
  assume_role_policy   = local.pod_trust.api
  max_session_duration = 3600
  tags                 = local.tags
}

resource "aws_iam_role" "worker" {
  name                 = "${local.name}-worker"
  assume_role_policy   = local.pod_trust.worker
  max_session_duration = 3600
  tags                 = local.tags
}

resource "aws_iam_role_policy" "application" {
  for_each = local.workload_roles
  name     = "application-data"
  role     = each.value.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Sid      = "OwnApplicationCredential"
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
        Resource = aws_secretsmanager_secret.application[each.key].arn
      },
      {
        Sid      = "ReadEvidenceObjects"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${aws_s3_bucket.documents.arn}/${local.workload_read_prefixes[each.key]}*"
      },
      {
        Sid      = "ListOnlyAssignedPrefixes"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.documents.arn
        Condition = { StringLike = { "s3:prefix" = concat(
          ["${local.workload_read_prefixes[each.key]}*"],
          each.key == "worker" ? ["${var.application_s3_prefixes.worker_write}*"] : []
        ) } }
      }
      ], each.key == "worker" ? [{
        Sid      = "WriteWorkerArtifacts"
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = "${aws_s3_bucket.documents.arn}/${var.application_s3_prefixes.worker_write}*"
        }] : [], [{
        Sid      = "DecryptOnlyAssignedObjectPrefixes"
        Effect   = "Allow"
        Action   = ["kms:Decrypt"]
        Resource = aws_kms_key.documents.arn
        Condition = {
          StringEquals = { "kms:ViaService" = "s3.${var.region}.amazonaws.com" }
          StringLike = { "kms:EncryptionContext:aws:s3:arn" = concat(
            ["${aws_s3_bucket.documents.arn}/${local.workload_read_prefixes[each.key]}*"],
            each.key == "worker" ? ["${aws_s3_bucket.documents.arn}/${var.application_s3_prefixes.worker_write}*"] : []
          ) }
        }
        }], each.key == "worker" ? [{
        Sid      = "EncryptOnlyWorkerArtifactObjects"
        Effect   = "Allow"
        Action   = ["kms:GenerateDataKey"]
        Resource = aws_kms_key.documents.arn
        Condition = {
          StringEquals = { "kms:ViaService" = "s3.${var.region}.amazonaws.com" }
          StringLike   = { "kms:EncryptionContext:aws:s3:arn" = "${aws_s3_bucket.documents.arn}/${var.application_s3_prefixes.worker_write}*" }
        }
    }] : [])
  })
}

resource "aws_eks_pod_identity_association" "application" {
  for_each             = local.workload_roles
  cluster_name         = aws_eks_cluster.main.name
  namespace            = local.namespace
  service_account      = "opspilot-${each.key}"
  role_arn             = each.value.arn
  disable_session_tags = false
  tags                 = local.tags
}

# Existing account-wide providers are referenced explicitly, never discovered or replaced.
resource "aws_iam_openid_connect_provider" "github" {
  for_each       = { for name, binding in local.github_binding : name => binding if binding.existing_provider_arn == null }
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
  tags           = local.tags
}

resource "aws_iam_role" "github_image_push" {
  for_each             = local.github_binding
  name                 = "${local.name}-image-push"
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = each.value.existing_provider_arn != null ? each.value.existing_provider_arn : aws_iam_openid_connect_provider.github[each.key].arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = { StringEquals = {
        "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub"                 = each.value.observed_subject
        "token.actions.githubusercontent.com:repository"          = each.value.repository
        "token.actions.githubusercontent.com:repository_id"       = each.value.repository_id
        "token.actions.githubusercontent.com:repository_owner_id" = each.value.repository_owner_id
        "token.actions.githubusercontent.com:environment"         = each.value.environment
        "token.actions.githubusercontent.com:ref"                 = each.value.ref
      } }
    }]
  })
  tags = local.tags
}

resource "aws_iam_role_policy" "github_image_push" {
  for_each = local.github_binding
  name     = "only-application-image-push"
  role     = aws_iam_role.github_image_push[each.key].name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "RegistryAuthentication"
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*"
      },
      {
        Sid    = "PushOnlyApplicationImages"
        Effect = "Allow"
        Action = [
          "ecr:CompleteLayerUpload", "ecr:UploadLayerPart", "ecr:InitiateLayerUpload",
          "ecr:BatchCheckLayerAvailability", "ecr:PutImage", "ecr:BatchGetImage",
        ]
        Resource = [for repository in aws_ecr_repository.application : repository.arn]
      },
    ]
  })
}
