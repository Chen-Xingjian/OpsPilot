resource "aws_db_subnet_group" "main" {
  name       = local.name
  subnet_ids = aws_subnet.database[*].id
}
resource "aws_db_parameter_group" "main" {
  name_prefix = "${local.name}-"
  family      = "postgres18"
  parameter {
    name         = "rds.force_ssl"
    value        = "1"
    apply_method = "pending-reboot"
  }
}
resource "aws_cloudwatch_log_group" "database" {
  for_each          = toset(["postgresql", "upgrade"])
  name              = "/aws/rds/instance/${local.name}/${each.key}"
  retention_in_days = var.log_retention_days
}
resource "aws_db_instance" "main" {
  identifier                      = local.name
  engine                          = "postgres"
  engine_version                  = var.rds_engine_version
  instance_class                  = var.rds_instance_class
  db_name                         = "opspilot"
  username                        = "opspilot_admin"
  manage_master_user_password     = true
  allocated_storage               = var.rds_storage_gib
  max_allocated_storage           = 0
  storage_type                    = "gp3"
  storage_encrypted               = true
  multi_az                        = false
  publicly_accessible             = false
  db_subnet_group_name            = aws_db_subnet_group.main.name
  vpc_security_group_ids          = [aws_security_group.database.id]
  parameter_group_name            = aws_db_parameter_group.main.name
  backup_retention_period         = var.backup_retention_days
  delete_automated_backups        = false
  deletion_protection             = true
  skip_final_snapshot             = false
  final_snapshot_identifier       = var.final_snapshot_identifier
  copy_tags_to_snapshot           = true
  apply_immediately               = false
  allow_major_version_upgrade     = false
  auto_minor_version_upgrade      = false
  enabled_cloudwatch_logs_exports = ["postgresql", "upgrade"]
  depends_on                      = [aws_cloudwatch_log_group.database]
  lifecycle { prevent_destroy = true }
}
resource "aws_s3_bucket" "documents" {
  bucket        = "${local.name}-${var.account_id}-sg-documents"
  force_destroy = false
  lifecycle { prevent_destroy = true }
}
resource "aws_s3_bucket_public_access_block" "documents" {
  bucket                  = aws_s3_bucket.documents.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_ownership_controls" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule { object_ownership = "BucketOwnerEnforced" }
}
resource "aws_s3_bucket_versioning" "documents" {
  bucket = aws_s3_bucket.documents.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_kms_key" "documents" {
  description             = "Dedicated encryption key for this demonstration's synthetic S3 documents."
  deletion_window_in_days = 30
  enable_key_rotation     = true
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "EnableSameAccountIAMDelegation"
      Effect    = "Allow"
      Principal = { AWS = "arn:aws:iam::${var.account_id}:root" }
      Action    = "kms:*"
      Resource  = "*"
    }]
  })
  lifecycle { prevent_destroy = true }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule {
    # Object encryption contexts permit prefix-bound runtime KMS permissions.
    bucket_key_enabled = false
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.documents.arn
    }
  }
}
resource "aws_s3_bucket_policy" "documents" {
  bucket = aws_s3_bucket.documents.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport", Effect = "Deny", Principal = "*", Action = "s3:*"
        Resource  = [aws_s3_bucket.documents.arn, "${aws_s3_bucket.documents.arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      # Missing encryption headers use the bucket's exact default key. Explicit
      # upload overrides must not select another algorithm or key.
      {
        Sid      = "DenyOtherEncryptionAlgorithm", Effect = "Deny", Principal = "*", Action = "s3:PutObject"
        Resource = "${aws_s3_bucket.documents.arn}/*"
        Condition = {
          Null            = { "s3:x-amz-server-side-encryption" = "false" }
          StringNotEquals = { "s3:x-amz-server-side-encryption" = "aws:kms" }
        }
      },
      {
        Sid      = "DenyOtherEncryptionKey", Effect = "Deny", Principal = "*", Action = "s3:PutObject"
        Resource = "${aws_s3_bucket.documents.arn}/*"
        Condition = {
          Null            = { "s3:x-amz-server-side-encryption-aws-kms-key-id" = "false" }
          StringNotEquals = { "s3:x-amz-server-side-encryption-aws-kms-key-id" = aws_kms_key.documents.arn }
        }
      },
      {
        Sid      = "DenyIncompleteKMSOverride", Effect = "Deny", Principal = "*", Action = "s3:PutObject"
        Resource = "${aws_s3_bucket.documents.arn}/*"
        Condition = {
          Null         = { "s3:x-amz-server-side-encryption-aws-kms-key-id" = "true" }
          StringEquals = { "s3:x-amz-server-side-encryption" = "aws:kms" }
        }
      },
      {
        Sid       = "DenyCustomerProvidedEncryption", Effect = "Deny", Principal = "*", Action = "s3:PutObject"
        Resource  = "${aws_s3_bucket.documents.arn}/*"
        Condition = { Null = { "s3:x-amz-server-side-encryption-customer-algorithm" = "false" } }
      }
    ]
  })
}
resource "aws_s3_bucket_lifecycle_configuration" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule {
    id     = "approved-synthetic-retention"
    status = "Enabled"
    filter { prefix = "synthetic/" }
    expiration { days = var.object_retention_days }
    noncurrent_version_expiration { noncurrent_days = var.object_retention_days }
    abort_incomplete_multipart_upload { days_after_initiation = 1 }
  }
  depends_on = [aws_s3_bucket_versioning.documents]
}
resource "aws_ecr_repository" "application" {
  for_each             = toset(["api", "web"])
  name                 = "${local.name}/${each.key}"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false
  image_scanning_configuration { scan_on_push = true }
  encryption_configuration { encryption_type = "AES256" }
}
resource "aws_ecr_lifecycle_policy" "application" {
  for_each   = aws_ecr_repository.application
  repository = each.value.name
  policy     = jsonencode({ rules = [{ rulePriority = 1, description = "Expire only untagged demonstration layers after approved retention", selection = { tagStatus = "untagged", countType = "sinceImagePushed", countUnit = "days", countNumber = var.object_retention_days }, action = { type = "expire" } }] })
}
# Metadata only: populate distinct least-privilege application credentials later.
# Neither runtime role receives the RDS managed administrator secret.
resource "aws_secretsmanager_secret" "application" {
  for_each                = toset(["api", "worker"])
  name                    = "/${local.name}/application/${each.key}"
  description             = "Separate non-administrator ${each.key} credentials; no secret value managed by Terraform."
  recovery_window_in_days = var.secret_recovery_days
  lifecycle { prevent_destroy = true }
}

# A delayed monthly alert, not a hard billing stop or a guarantee of complete tag coverage.
# The existing SNS topic policy, subscriber delivery and activated cost tag need real proof.
resource "aws_budgets_budget" "demonstration" {
  account_id   = var.account_id
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  cost_filter {
    name   = "TagKeyValue"
    values = ["user:Environment${"$"}${var.deployment_id}"]
  }
  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 80
    threshold_type            = "PERCENTAGE"
    notification_type         = "ACTUAL"
    subscriber_sns_topic_arns = [var.budget_alert_sns_topic_arn]
  }
  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 100
    threshold_type            = "PERCENTAGE"
    notification_type         = "FORECASTED"
    subscriber_sns_topic_arns = [var.budget_alert_sns_topic_arn]
  }
}
