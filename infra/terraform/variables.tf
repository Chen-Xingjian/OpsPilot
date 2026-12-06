variable "account_id" {
  description = "Actual approved account ID; the provider verifies the active identity."
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "Supply an explicit 12-digit AWS account ID."
  }
}

variable "region" {
  type    = string
  default = "ap-southeast-1"
  validation {
    condition     = var.region == "ap-southeast-1"
    error_message = "This demonstration is scoped to Singapore ap-southeast-1."
  }
}

variable "deployment_id" {
  type        = string
  description = "Unique demonstration resource/state identity; not a permanent environment name."
  validation {
    condition     = can(regex("^opspilot-demo-[a-z0-9-]{1,16}$", var.deployment_id))
    error_message = "Use opspilot-demo- followed by 1-16 lowercase letters, digits or hyphens."
  }
}

variable "owner" {
  type        = string
  description = "Actual person accountable for the demonstration, costs and teardown."
  validation {
    condition     = length(trimspace(var.owner)) >= 2
    error_message = "A real owner is required."
  }
}

variable "authorization_reference" {
  type        = string
  description = "Reference to the exact approved account/resource/cost execution decision; a value alone is not authorization."
  validation {
    condition     = length(trimspace(var.authorization_reference)) >= 8
    error_message = "Reference the approved execution decision."
  }
}

variable "budget_usd" {
  type        = number
  description = "Owner-approved total demonstration budget; metadata, not a billing hard cap."
  validation {
    condition     = var.budget_usd > 0 && var.budget_usd <= 10000
    error_message = "A positive approved USD budget is required."
  }
}

variable "run_hours" {
  type        = number
  description = "Approved run window, at most 168 hours; teardown is an explicit operation."
  validation {
    condition     = var.run_hours > 0 && var.run_hours <= 168 && floor(var.run_hours) == var.run_hours
    error_message = "The demonstration window must be greater than 0 and at most 168 hours."
  }
}

variable "expires_at" {
  type        = string
  description = "Approved RFC3339 UTC teardown deadline; the tag does not trigger automatic deletion."
  validation {
    condition     = can(formatdate("YYYY-MM-DD", var.expires_at)) && endswith(var.expires_at, "Z")
    error_message = "Supply an explicit RFC3339 UTC deadline ending in Z."
  }
}

variable "log_retention_days" {
  type        = number
  description = "Approved short-lived demonstration control-plane log retention."
  validation {
    condition     = contains([1, 3, 7, 14, 30], var.log_retention_days)
    error_message = "Choose an approved demonstration retention period of 1, 3, 7, 14 or 30 days."
  }
}

variable "kubernetes_version" {
  type        = string
  description = "Explicit minor version verified in standard support and available to the target account; no implicit latest."
  validation {
    condition     = can(regex("^1\\.[0-9]{2}$", var.kubernetes_version)) && try(tonumber(split(".", var.kubernetes_version)[1]) >= 28, false)
    error_message = "Supply an explicit Kubernetes minor >=1.28 for the default encryption contract; verify actual account availability and standard support separately."
  }
}

variable "availability_zones" {
  type        = list(string)
  description = "Two account-verified Singapore AZ names."
  validation {
    condition     = length(distinct(var.availability_zones)) == 2 && length(var.availability_zones) == 2 && alltrue([for az in var.availability_zones : can(regex("^ap-southeast-1[a-z]$", az))])
    error_message = "Provide exactly two distinct verified Singapore AZ names."
  }
}


variable "operator_private_cidrs" {
  type        = set(string)
  description = "Approved routed RFC1918 sources for the private EKS/Argo APIs; no VPN is created."
  validation {
    condition = length(var.operator_private_cidrs) > 0 && alltrue([
      for cidr in var.operator_private_cidrs : can(cidrnetmask(cidr)) && can(regex("^(10\\.|192\\.168\\.|172\\.(1[6-9]|2[0-9]|3[01])\\.)", cidr)) && try(tonumber(split("/", cidr)[1]) >= 16, false)
    ])
    error_message = "Use nonempty valid RFC1918 IPv4 CIDRs with /16 or narrower prefixes."
  }
}

variable "alb_scheme" {
  type        = string
  description = "Explicit future controller-owned ALB exposure; does not create an ALB or application."
  validation {
    condition     = contains(["internal", "internet-facing"], var.alb_scheme)
    error_message = "Choose the reviewed internal or internet-facing ALB scheme explicitly."
  }
}

variable "alb_client_cidrs" {
  type        = set(string)
  description = "Explicit approved HTTPS clients; global ingress is not accepted by this demonstration."
  validation {
    condition = length(var.alb_client_cidrs) > 0 && alltrue([
      for cidr in var.alb_client_cidrs : can(cidrnetmask(cidr)) && try(tonumber(split("/", cidr)[1]) >= 16, false)
    ])
    error_message = "Supply valid explicit IPv4 HTTPS client CIDRs with /16 or narrower prefixes."
  }
  validation {
    condition     = var.alb_scheme != "internal" || alltrue([for cidr in var.alb_client_cidrs : can(regex("^(10\\.|192\\.168\\.|172\\.(1[6-9]|2[0-9]|3[01])\\.)", cidr))])
    error_message = "Internal ALB clients must be routed private RFC1918 networks."
  }
}

variable "certificate_arn" {
  type        = string
  description = "Existing verified same-account Singapore ACM certificate; no certificate or DNS validation is invented."
  validation {
    condition     = can(regex("^arn:aws:acm:ap-southeast-1:${var.account_id}:certificate/[0-9a-f-]{36}$", var.certificate_arn))
    error_message = "Supply a verified same-account Singapore certificate ARN."
  }
}

variable "rds_engine_version" {
  type        = string
  description = "Reviewed RDS engine 18.6; account/region orderability and extension SQL still require real proof."
  validation {
    condition     = var.rds_engine_version == "18.6"
    error_message = "The reviewed database engine contract is exactly 18.6; changes need new evidence."
  }
}

variable "rds_instance_class" {
  type        = string
  description = "Explicit approved single-AZ demonstration size; not a capacity or availability promise."
  validation {
    condition     = var.rds_instance_class == "db.t4g.small"
    error_message = "The bounded forecast uses db.t4g.small; re-review other sizes."
  }
}

variable "rds_storage_gib" {
  type        = number
  description = "Fixed 20 GiB encrypted gp3 storage; autoscaling is disabled to avoid an implicit cost expansion."
  validation {
    condition     = var.rds_storage_gib == 20
    error_message = "The reviewed demonstration allocates exactly 20 GiB."
  }
}

variable "backup_retention_days" {
  type        = number
  description = "Explicit approved RDS automatic backup retention; final snapshots remain separate retained assets."
  validation {
    condition     = contains([1, 3, 7, 14, 30, 35], var.backup_retention_days)
    error_message = "Choose an explicit supported backup retention of 1, 3, 7, 14, 30 or 35 days."
  }
}

variable "object_retention_days" {
  type        = number
  description = "Approved expiration for synthetic S3 objects and noncurrent versions; not an automatic bucket teardown."
  validation {
    condition     = floor(var.object_retention_days) == var.object_retention_days && var.object_retention_days >= 7 && var.object_retention_days <= 90
    error_message = "Choose an integer synthetic object retention between 7 and 90 days."
  }
}

variable "secret_recovery_days" {
  type        = number
  description = "Approved Secrets Manager deletion recovery window; force deletion is not allowed."
  validation {
    condition     = floor(var.secret_recovery_days) == var.secret_recovery_days && var.secret_recovery_days >= 7 && var.secret_recovery_days <= 30
    error_message = "Choose 7 to 30 days for reversible secret deletion."
  }
}

variable "final_snapshot_identifier" {
  type        = string
  description = "Explicit unique retained final snapshot name; deleting protection requires a separately reviewed change."
  validation {
    condition     = can(regex("^${var.deployment_id}-final-[a-z0-9][a-z0-9-]{3,24}$", var.final_snapshot_identifier)) && !endswith(var.final_snapshot_identifier, "-") && !strcontains(var.final_snapshot_identifier, "--")
    error_message = "Use a unique deployment-prefixed final snapshot identifier."
  }
}

variable "budget_alert_sns_topic_arn" {
  type        = string
  description = "Existing same-account Singapore SNS topic with separately verified Budgets publish policy and confirmed subscribers."
  validation {
    condition     = can(regex("^arn:aws:sns:ap-southeast-1:${var.account_id}:[A-Za-z0-9_-]{1,256}$", var.budget_alert_sns_topic_arn))
    error_message = "Supply an explicit same-account Singapore standard SNS topic ARN; notification delivery remains unverified."
  }
}

variable "node_https_egress_cidrs" {
  type        = set(string)
  description = "Explicit approved destination IPv4 networks for node HTTPS through NAT. No default working AWS endpoint set, DNS allowlist or reachability proof is supplied."
  validation {
    condition = length(var.node_https_egress_cidrs) > 0 && alltrue([
      for cidr in var.node_https_egress_cidrs : can(cidrnetmask(cidr)) && try(tonumber(split("/", cidr)[1]) >= 16, false)
    ])
    error_message = "Supply nonempty explicit destination IPv4 CIDRs with /16 or narrower prefixes; 0.0.0.0/0 and broad ranges are forbidden."
  }
}
