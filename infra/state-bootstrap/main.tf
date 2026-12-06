terraform {
  required_version = "= 1.16.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.67.0"
    }
  }
  # Bootstrap has a separate, initially local protected state; never use N04 state.
  backend "local" {}
}

provider "aws" {
  region              = "ap-southeast-1"
  allowed_account_ids = [var.account_id]
  default_tags {
    tags = {
      Project          = "OpsPilot"
      Environment      = var.environment
      Scope            = "N21-state-bootstrap"
      Owner            = var.owner
      AuthorizationRef = var.authorization_reference
      ManagedBy        = "Terraform"
    }
  }
}

variable "account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "An explicitly approved 12-digit account is required."
  }
}
variable "environment" {
  type = string
  validation {
    condition     = can(regex("^opspilot-demo-[a-z0-9]{3,12}$", var.environment))
    error_message = "Use an explicit opspilot-demo- name with a 3-12 character suffix."
  }
}
variable "owner" {
  type = string
  validation {
    condition     = length(trimspace(var.owner)) >= 2
    error_message = "Record the actual state and cost owner."
  }
}
variable "authorization_reference" {
  type = string
  validation {
    condition     = length(trimspace(var.authorization_reference)) >= 8
    error_message = "An exact bootstrap execution decision is required; text alone is not permission."
  }
}
variable "state_operator_role_arn" {
  type = string
  validation {
    condition     = can(regex("^arn:aws:iam::${var.account_id}:role/[A-Za-z0-9+=,.@_/-]+$", var.state_operator_role_arn))
    error_message = "Supply a specific existing same-account short-lived operator role, without wildcards."
  }
}

locals {
  bucket_name = "${var.environment}-${var.account_id}-state"
  state_key   = "n21/demo.tfstate"
}

resource "aws_kms_key" "state" {
  description             = "Dedicated OpsPilot Terraform state encryption; no application access."
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "AccountRecoveryAndIAMDelegation", Effect = "Allow", Action = "kms:*"
      Principal = { AWS = "arn:aws:iam::${var.account_id}:root" }, Resource = "*"
    }]
  })
  lifecycle { prevent_destroy = true }
}
resource "aws_s3_bucket" "state" {
  bucket        = local.bucket_name
  force_destroy = false
  lifecycle { prevent_destroy = true }
}
resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id
  rule { object_ownership = "BucketOwnerEnforced" }
}
resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.state.arn
    }
    bucket_key_enabled = true
  }
}
resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport", Effect = "Deny", Principal = "*", Action = "s3:*"
        Resource  = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Sid      = "DenyWrongExplicitEncryption", Effect = "Deny", Principal = "*", Action = "s3:PutObject"
        Resource = "${aws_s3_bucket.state.arn}/*"
        Condition = {
          Null            = { "s3:x-amz-server-side-encryption" = "false" }
          StringNotEquals = { "s3:x-amz-server-side-encryption" = "aws:kms" }
        }
      },
      {
        Sid      = "DenyWrongKmsKey", Effect = "Deny", Principal = "*", Action = "s3:PutObject"
        Resource = "${aws_s3_bucket.state.arn}/*"
        Condition = {
          StringEquals    = { "s3:x-amz-server-side-encryption" = "aws:kms" }
          StringNotEquals = { "s3:x-amz-server-side-encryption-aws-kms-key-id" = aws_kms_key.state.arn }
        }
      },
      {
        Sid       = "DenyCustomerEncryption", Effect = "Deny", Principal = "*", Action = "s3:PutObject"
        Resource  = "${aws_s3_bucket.state.arn}/*"
        Condition = { Null = { "s3:x-amz-server-side-encryption-customer-algorithm" = "false" } }
      },
      {
        Sid       = "DenyOtherPrincipals", Effect = "Deny", Principal = "*", Action = "s3:*"
        Resource  = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
        Condition = { ArnNotEquals = { "aws:PrincipalArn" = [var.state_operator_role_arn, "arn:aws:iam::${var.account_id}:root"] } }
      }
    ]
  })
  depends_on = [aws_s3_bucket_public_access_block.state]
}

# The approved administrator attaches this policy separately to the specified
# operator. This stack never grants arbitrary existing roles new permissions.
resource "aws_iam_policy" "state_access" {
  name = "${var.environment}-state-access"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "ListOnlyStatePrefix", Effect = "Allow", Action = ["s3:ListBucket"]
        Resource  = aws_s3_bucket.state.arn
        Condition = { StringLike = { "s3:prefix" = [local.state_key, "${local.state_key}.tflock"] } }
      },
      {
        Sid      = "ReadWriteState", Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"]
        Resource = "${aws_s3_bucket.state.arn}/${local.state_key}"
      },
      {
        Sid      = "ManageNativeLock", Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.state.arn}/${local.state_key}.tflock"
      },
      {
        Sid       = "StateEncryptionOnly", Effect = "Allow", Action = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
        Resource  = aws_kms_key.state.arn
        Condition = { StringEquals = { "kms:ViaService" = "s3.ap-southeast-1.amazonaws.com" } }
      }
    ]
  })
}
output "backend_configuration" {
  value = {
    bucket              = aws_s3_bucket.state.id
    key                 = local.state_key
    region              = "ap-southeast-1"
    encrypt             = true
    kms_key_id          = aws_kms_key.state.arn
    use_lockfile        = true
    allowed_account_ids = [var.account_id]
  }
  description = "Non-secret backend references only. Apply authority and real locking remain unverified."
}
output "state_access_policy_arn" { value = aws_iam_policy.state_access.arn }
