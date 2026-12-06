# Synthetic configuration only. No real account API or apply.
mock_provider "aws" {
  override_during = plan
  mock_resource "aws_s3_bucket" {
    defaults = { id = "opspilot-demo-test-111122223333-state", arn = "arn:aws:s3:::opspilot-demo-test-111122223333-state" }
  }
  mock_resource "aws_kms_key" {
    defaults = { arn = "arn:aws:kms:ap-southeast-1:111122223333:key/11111111-2222-3333-4444-555555555555" }
  }
}
variables {
  account_id              = "111122223333"
  environment             = "opspilot-demo-test"
  owner                   = "synthetic-owner"
  authorization_reference = "MOCK_ONLY_NOT_AUTHORIZED"
  state_operator_role_arn = "arn:aws:iam::111122223333:role/mock-operator"
}
run "protected_state" {
  command = plan
  assert {
    condition     = aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled" && !aws_s3_bucket.state.force_destroy
    error_message = "State history must be retained; force destruction is forbidden."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.state.block_public_acls && aws_s3_bucket_public_access_block.state.block_public_policy && aws_s3_bucket_public_access_block.state.ignore_public_acls && aws_s3_bucket_public_access_block.state.restrict_public_buckets
    error_message = "All four state public-access protections are mandatory."
  }
  assert {
    condition     = aws_kms_key.state.enable_key_rotation && aws_kms_key.state.deletion_window_in_days == 30
    error_message = "State encryption keys need rotation and the full recovery window."
  }
  assert {
    condition     = output.backend_configuration.encrypt && output.backend_configuration.use_lockfile && output.backend_configuration.key == "n21/demo.tfstate"
    error_message = "The main stack uses encryption, a separate key and native locking."
  }
}
run "reject_wildcard_operator" {
  command = plan
  variables { state_operator_role_arn = "arn:aws:iam::111122223333:role/*" }
  expect_failures = [var.state_operator_role_arn]
}
run "reject_cross_account_operator" {
  command = plan
  variables { state_operator_role_arn = "arn:aws:iam::999999999999:role/mock-operator" }
  expect_failures = [var.state_operator_role_arn]
}
run "reject_empty_authority" {
  command = plan
  variables { authorization_reference = "" }
  expect_failures = [var.authorization_reference]
}
run "reject_ambiguous_environment" {
  command = plan
  variables { environment = "prod" }
  expect_failures = [var.environment]
}

run "state_identity_and_encryption_denials" {
  command = plan
  assert {
    condition     = jsondecode(aws_s3_bucket_policy.state.policy).Statement[1].Condition.StringNotEquals["s3:x-amz-server-side-encryption"] == "aws:kms" && jsondecode(aws_s3_bucket_policy.state.policy).Statement[2].Condition.StringNotEquals["s3:x-amz-server-side-encryption-aws-kms-key-id"] == aws_kms_key.state.arn
    error_message = "Explicit non-KMS or wrong-key uploads must be denied, including an omitted key with explicit KMS encryption."
  }
  assert {
    condition     = jsondecode(aws_s3_bucket_policy.state.policy).Statement[4].Condition.ArnNotEquals["aws:PrincipalArn"] == [var.state_operator_role_arn, "arn:aws:iam::${var.account_id}:root"]
    error_message = "Application and publisher roles cannot access state."
  }
  assert {
    condition     = !contains(jsondecode(aws_iam_policy.state_access.policy).Statement[1].Action, "s3:DeleteObject") && contains(jsondecode(aws_iam_policy.state_access.policy).Statement[2].Action, "s3:DeleteObject")
    error_message = "The operator can remove a lock, not the state object."
  }
}
