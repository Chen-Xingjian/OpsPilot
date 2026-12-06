# All identities below are synthetic mock fixtures, not observed owner claims.
mock_provider "aws" {
  override_during = plan
  mock_resource "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com" }
  }
  mock_resource "aws_kms_key" {
    defaults = { arn = "arn:aws:kms:ap-southeast-1:111122223333:key/11111111-2222-3333-4444-555555555555" }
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

run "unobserved_github_has_no_trust" {
  command = plan
  assert {
    condition     = length(aws_iam_role.github_image_push) == 0 && length(aws_iam_openid_connect_provider.github) == 0
    error_message = "Missing actual claims must not create a publisher trust or an identity provider."
  }
  assert {
    condition     = jsondecode(aws_iam_role.cluster.assume_role_policy).Statement[0].Condition.ArnEquals["aws:SourceArn"] == "arn:aws:eks:ap-southeast-1:111122223333:cluster/opspilot-demo-mock"
    error_message = "The EKS service trust must be limited to this exact cluster."
  }
  assert {
    condition     = aws_eks_capability.argocd.configuration[0].argo_cd[0].network_access[0].vpce_ids == toset(["vpce-0123456789abcdef0"]) && aws_eks_capability.argocd.delete_propagation_policy == "RETAIN"
    error_message = "Argo must use the private endpoint and explicit retained-workload deletion semantics."
  }
  assert {
    condition     = aws_eks_access_policy_association.argocd.access_scope[0].type == "namespace" && aws_eks_access_policy_association.argocd.access_scope[0].namespaces == toset(["opspilot"])
    error_message = "Additional Argo workload access must not include other namespaces; AWS-managed baseline access is separate."
  }
}

run "scoped_pod_permissions" {
  command = plan
  assert {
    condition = jsondecode(aws_iam_role.api.assume_role_policy).Statement[0].Condition.StringEquals == {
      "aws:RequestTag/eks-cluster-arn"            = "arn:aws:eks:ap-southeast-1:111122223333:cluster/opspilot-demo-mock"
      "aws:RequestTag/kubernetes-namespace"       = "opspilot"
      "aws:RequestTag/kubernetes-service-account" = "opspilot-api"
    } && jsondecode(aws_iam_role.worker.assume_role_policy).Statement[0].Condition.StringEquals["aws:RequestTag/kubernetes-service-account"] == "opspilot-worker"
    error_message = "Other clusters, namespaces or service accounts must not match Pod Identity trust."
  }
  assert {
    condition = alltrue([for role in ["api", "worker"] :
      jsondecode(aws_iam_role_policy.application[role].policy).Statement[0].Resource == "arn:aws:secretsmanager:ap-southeast-1:111122223333:secret:opspilot-demo-mock/${role}-abcdef"
    ])
    error_message = "Each workload may read only its application credential; neither gets another workload or RDS master credential."
  }
  assert {
    condition     = toset(flatten([for statement in jsondecode(aws_iam_role_policy.application["api"].policy).Statement : statement.Action])) == toset(["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret", "s3:GetObject", "s3:ListBucket", "kms:Decrypt"])
    error_message = "API permissions must exclude writes, deletes, IAM, STS and database administrator access."
  }
  assert {
    condition     = toset(flatten([for statement in jsondecode(aws_iam_role_policy.application["worker"].policy).Statement : statement.Action])) == toset(["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret", "s3:GetObject", "s3:ListBucket", "s3:PutObject", "kms:Decrypt", "kms:GenerateDataKey"]) && jsondecode(aws_iam_role_policy.application["worker"].policy).Statement[3].Resource == "arn:aws:s3:::opspilot-demo-mock-documents/synthetic/workflow-artifacts/*"
    error_message = "Worker writes must remain confined to its artifact prefix without deletion or evidence mutation."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.application["api"].policy).Statement[2].Condition.StringLike["s3:prefix"] == ["synthetic/policies/*"] && alltrue([for association in aws_eks_pod_identity_association.application : !association.disable_session_tags])
    error_message = "Bucket listing must not disclose other prefixes, and Pod Identity trust requires session tags."
  }
}

run "exact_github_immutable_subject" {
  command = plan
  variables {
    github_oidc = {
      observed_subject      = "repo:synthetic-owner@123/synthetic-repo@456:environment:demo"
      observed_audience     = "sts.amazonaws.com"
      repository            = "synthetic-owner/synthetic-repo"
      repository_id         = "456"
      repository_owner_id   = "123"
      environment           = "demo"
      ref                   = "refs/heads/main"
      observation_reference = "SYNTHETIC_MOCK_ONLY"
      existing_provider_arn = "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com"
    }
  }
  assert {
    condition = jsondecode(aws_iam_role.github_image_push["publisher"].assume_role_policy).Statement[0].Condition == { StringEquals = {
      "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
      "token.actions.githubusercontent.com:sub"                 = "repo:synthetic-owner@123/synthetic-repo@456:environment:demo"
      "token.actions.githubusercontent.com:repository"          = "synthetic-owner/synthetic-repo"
      "token.actions.githubusercontent.com:repository_id"       = "456"
      "token.actions.githubusercontent.com:repository_owner_id" = "123"
      "token.actions.githubusercontent.com:environment"         = "demo"
      "token.actions.githubusercontent.com:ref"                 = "refs/heads/main"
    } }
    error_message = "Publisher trust must compare all observed identity/environment/branch claims exactly, with no wildcard or IfExists condition."
  }
  assert {
    condition     = length(aws_iam_openid_connect_provider.github) == 0 && aws_iam_role.github_image_push["publisher"].max_session_duration == 3600
    error_message = "Do not replace a shared provider or create long-lived publisher credentials."
  }
  assert {
    condition     = toset(flatten([for statement in jsondecode(aws_iam_role_policy.github_image_push["publisher"].policy).Statement : statement.Action])) == toset(["ecr:GetAuthorizationToken", "ecr:CompleteLayerUpload", "ecr:UploadLayerPart", "ecr:InitiateLayerUpload", "ecr:BatchCheckLayerAvailability", "ecr:PutImage", "ecr:BatchGetImage"]) && toset(jsondecode(aws_iam_role_policy.github_image_push["publisher"].policy).Statement[1].Resource) == toset(["arn:aws:ecr:ap-southeast-1:111122223333:repository/opspilot-demo-mock/api", "arn:aws:ecr:ap-southeast-1:111122223333:repository/opspilot-demo-mock/web"])
    error_message = "Image push must not grant IAM/PassRole, EKS/deployment, state, secret or non-application repository access."
  }
}

run "legacy_subject_still_binds_immutable_ids" {
  command = plan
  variables {
    github_oidc = {
      observed_subject      = "repo:synthetic-owner/synthetic-repo:environment:demo"
      observed_audience     = "sts.amazonaws.com"
      repository            = "synthetic-owner/synthetic-repo"
      repository_id         = "456"
      repository_owner_id   = "123"
      environment           = "demo"
      ref                   = "refs/heads/main"
      observation_reference = "SYNTHETIC_MOCK_ONLY"
    }
  }
  assert {
    condition     = length(aws_iam_openid_connect_provider.github) == 1 && jsondecode(aws_iam_role.github_image_push["publisher"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:repository_id"] == "456"
    error_message = "Legacy mutable-name subjects must still pin immutable identity claims."
  }
}

run "reject_wildcard_subject" {
  command = plan
  variables {
    github_oidc = {
      observed_subject      = "repo:synthetic-owner/*:environment:demo"
      observed_audience     = "sts.amazonaws.com"
      repository            = "synthetic-owner/synthetic-repo"
      repository_id         = "456"
      repository_owner_id   = "123"
      environment           = "demo"
      ref                   = "refs/heads/main"
      observation_reference = "SYNTHETIC_MOCK_ONLY"
    }
  }
  expect_failures = [var.github_oidc]
}

run "reject_other_audience" {
  command = plan
  variables {
    github_oidc = {
      observed_subject      = "repo:synthetic-owner@123/synthetic-repo@456:environment:demo"
      observed_audience     = "attacker.example"
      repository            = "synthetic-owner/synthetic-repo"
      repository_id         = "456"
      repository_owner_id   = "123"
      environment           = "demo"
      ref                   = "refs/heads/main"
      observation_reference = "SYNTHETIC_MOCK_ONLY"
    }
  }
  expect_failures = [var.github_oidc]
}

run "reject_recycled_repository" {
  command = plan
  variables {
    github_oidc = {
      observed_subject      = "repo:synthetic-owner@123/synthetic-repo@456:environment:demo"
      observed_audience     = "sts.amazonaws.com"
      repository            = "synthetic-owner/synthetic-repo"
      repository_id         = "789"
      repository_owner_id   = "123"
      environment           = "demo"
      ref                   = "refs/heads/main"
      observation_reference = "SYNTHETIC_MOCK_ONLY"
    }
  }
  expect_failures = [var.github_oidc]
}

run "reject_transferred_owner" {
  command = plan
  variables {
    github_oidc = {
      observed_subject      = "repo:synthetic-owner@123/synthetic-repo@456:environment:demo"
      observed_audience     = "sts.amazonaws.com"
      repository            = "synthetic-owner/synthetic-repo"
      repository_id         = "456"
      repository_owner_id   = "789"
      environment           = "demo"
      ref                   = "refs/heads/main"
      observation_reference = "SYNTHETIC_MOCK_ONLY"
    }
  }
  expect_failures = [var.github_oidc]
}

run "reject_environment_mismatch" {
  command = plan
  variables {
    github_oidc = {
      observed_subject      = "repo:synthetic-owner@123/synthetic-repo@456:environment:demo"
      observed_audience     = "sts.amazonaws.com"
      repository            = "synthetic-owner/synthetic-repo"
      repository_id         = "456"
      repository_owner_id   = "123"
      environment           = "production"
      ref                   = "refs/heads/main"
      observation_reference = "SYNTHETIC_MOCK_ONLY"
    }
  }
  expect_failures = [var.github_oidc]
}

run "reject_pull_request_ref" {
  command = plan
  variables {
    github_oidc = {
      observed_subject      = "repo:synthetic-owner@123/synthetic-repo@456:environment:demo"
      observed_audience     = "sts.amazonaws.com"
      repository            = "synthetic-owner/synthetic-repo"
      repository_id         = "456"
      repository_owner_id   = "123"
      environment           = "demo"
      ref                   = "refs/pull/1/merge"
      observation_reference = "SYNTHETIC_MOCK_ONLY"
    }
  }
  expect_failures = [var.github_oidc]
}

run "reject_cross_account_provider" {
  command = plan
  variables {
    github_oidc = {
      observed_subject      = "repo:synthetic-owner@123/synthetic-repo@456:environment:demo"
      observed_audience     = "sts.amazonaws.com"
      repository            = "synthetic-owner/synthetic-repo"
      repository_id         = "456"
      repository_owner_id   = "123"
      environment           = "demo"
      ref                   = "refs/heads/main"
      observation_reference = "SYNTHETIC_MOCK_ONLY"
      existing_provider_arn = "arn:aws:iam::444455556666:oidc-provider/token.actions.githubusercontent.com"
    }
  }
  expect_failures = [var.github_oidc]
}

run "reject_missing_claim_observation" {
  command = plan
  variables {
    github_oidc = {
      observed_subject      = "repo:synthetic-owner@123/synthetic-repo@456:environment:demo"
      observed_audience     = "sts.amazonaws.com"
      repository            = "synthetic-owner/synthetic-repo"
      repository_id         = "456"
      repository_owner_id   = "123"
      environment           = "demo"
      ref                   = "refs/heads/main"
      observation_reference = ""
    }
  }
  expect_failures = [var.github_oidc]
}

run "reject_writable_evidence_prefix" {
  command = plan
  variables { application_s3_prefixes = { api_read = "synthetic/policies/", worker_read = "synthetic/policies/", worker_write = "synthetic/policies/output/" } }
  expect_failures = [var.application_s3_prefixes]
}
run "reject_wildcard_object_prefix" {
  command = plan
  variables { application_s3_prefixes = { api_read = "*/", worker_read = "synthetic/policies/", worker_write = "synthetic/artifacts/" } }
  expect_failures = [var.application_s3_prefixes]
}
run "reject_cross_account_operator" {
  command = plan
  variables { operator_role_arn = "arn:aws:iam::444455556666:role/other-operator" }
  expect_failures = [var.operator_role_arn]
}
run "reject_public_operator_network" {
  command = plan
  variables { operator_private_cidrs = ["0.0.0.0/0"] }
  expect_failures = [var.operator_private_cidrs]
}
run "reject_cross_region_account_identity_center" {
  command = plan
  variables {
    identity_center_instance_arn = "arn:aws:sso:::instance/ins-0123456789abcdef"
    identity_center_region       = "us-east-1"
  }
  expect_failures = [var.identity_center_region]
}

run "reject_objects_outside_retention_prefix" {
  command = plan
  variables { application_s3_prefixes = { api_read = "policies/", worker_read = "synthetic/policies/", worker_write = "synthetic/artifacts/" } }
  expect_failures = [var.application_s3_prefixes]
}

run "reject_publisher_as_cluster_operator" {
  command = plan
  variables { operator_role_arn = "arn:aws:iam::111122223333:role/opspilot-demo-mock-image-push" }
  expect_failures = [var.operator_role_arn]
}

run "kms_cannot_cross_key_service_or_prefix" {
  command = plan
  assert {
    condition = alltrue([for role in ["api", "worker"] : alltrue([
      for statement in jsondecode(aws_iam_role_policy.application[role].policy).Statement :
      statement.Resource == "arn:aws:kms:ap-southeast-1:111122223333:key/11111111-2222-3333-4444-555555555555" &&
      statement.Condition.StringEquals["kms:ViaService"] == "s3.ap-southeast-1.amazonaws.com"
      if startswith(statement.Action[0], "kms:")
    ])])
    error_message = "No workload may use another encryption key, raw KMS calls or a different service/region."
  }
  assert {
    condition = one([
      for statement in jsondecode(aws_iam_role_policy.application["api"].policy).Statement :
      statement.Condition.StringLike["kms:EncryptionContext:aws:s3:arn"]
      if statement.Sid == "DecryptOnlyAssignedObjectPrefixes"
    ]) == ["arn:aws:s3:::opspilot-demo-mock-documents/synthetic/policies/*"]
    error_message = "API KMS decryption must not cover worker artifacts or other object prefixes."
  }
  assert {
    condition = one([
      for statement in jsondecode(aws_iam_role_policy.application["worker"].policy).Statement :
      statement.Condition.StringLike["kms:EncryptionContext:aws:s3:arn"]
      if statement.Sid == "EncryptOnlyWorkerArtifactObjects"
    ]) == "arn:aws:s3:::opspilot-demo-mock-documents/synthetic/workflow-artifacts/*"
    error_message = "Worker KMS data-key creation must not encrypt/overwrite evidence or other prefixes."
  }
  assert {
    condition = toset(one([
      for statement in jsondecode(aws_iam_role_policy.application["worker"].policy).Statement :
      statement.Condition.StringLike["kms:EncryptionContext:aws:s3:arn"]
      if statement.Sid == "DecryptOnlyAssignedObjectPrefixes"
    ])) == toset(["arn:aws:s3:::opspilot-demo-mock-documents/synthetic/policies/*", "arn:aws:s3:::opspilot-demo-mock-documents/synthetic/workflow-artifacts/*"])
    error_message = "Multipart encryption may decrypt only the worker's read/write prefixes; this grants no S3 GetObject on artifacts."
  }
}
