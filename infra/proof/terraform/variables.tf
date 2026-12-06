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
    error_message = "This proof is scoped to Singapore ap-southeast-1."
  }
}

variable "proof_id" {
  type        = string
  description = "Unique proof resource/state identity; not a permanent environment name."
  validation {
    condition     = can(regex("^opspilot-proof-[a-z0-9-]{1,16}$", var.proof_id))
    error_message = "Use opspilot-proof- followed by 1-16 lowercase letters, digits or hyphens."
  }
}

variable "owner" {
  type        = string
  description = "Actual person accountable for the proof, costs and teardown."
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
  description = "Owner-approved total proof budget; metadata, not a billing hard cap."
  validation {
    condition     = var.budget_usd > 0
    error_message = "A positive approved USD budget is required."
  }
}

variable "proof_hours" {
  type        = number
  description = "Approved run window, at most 24 hours; teardown is an explicit operation."
  validation {
    condition     = var.proof_hours > 0 && var.proof_hours <= 24
    error_message = "The proof window must be greater than 0 and at most 24 hours."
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
  description = "Approved short-lived proof control-plane log retention."
  validation {
    condition     = contains([1, 3, 7], var.log_retention_days)
    error_message = "Choose an approved proof retention period of 1, 3 or 7 days."
  }
}

variable "kubernetes_version" {
  type        = string
  description = "Explicit minor version verified in standard support and available to the target account; no implicit latest."
  validation {
    condition     = can(regex("^1\\.[0-9]{2}$", var.kubernetes_version))
    error_message = "Supply a verified explicit Kubernetes minor version such as 1.xx."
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

variable "operator_role_arn" {
  type        = string
  description = "Existing approved same-account role for explicit cluster-scoped proof bootstrap/cleanup."
  validation {
    condition     = can(regex("^arn:aws:iam::${var.account_id}:role/.+$", var.operator_role_arn))
    error_message = "The operator must be an explicit role in the approved account."
  }
}

variable "operator_private_cidrs" {
  type        = set(string)
  description = "Routed private runner/VPN source CIDRs for EKS/Argo access; this stack creates no VPN or public jump host."
  validation {
    condition = length(var.operator_private_cidrs) > 0 && alltrue([
      for cidr in var.operator_private_cidrs : can(cidrnetmask(cidr)) && can(regex("^(10\\.|192\\.168\\.|172\\.(1[6-9]|2[0-9]|3[01])\\.)", cidr)) && try(tonumber(split("/", cidr)[1]) >= 16, false)
    ])
    error_message = "Use nonempty RFC1918 IPv4 source CIDRs with /16 or narrower prefixes."
  }
}

variable "identity_center_instance_arn" {
  type        = string
  description = "Existing, verified IAM Identity Center instance; distinct from Cognito."
  validation {
    condition     = can(regex("^arn:aws:sso:::instance/(sso)?ins-[a-zA-Z0-9-]+$", var.identity_center_instance_arn))
    error_message = "Supply the verified Identity Center instance ARN."
  }
}

variable "identity_center_region" {
  type        = string
  description = "Actual region hosting the verified Identity Center instance."
  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[0-9]$", var.identity_center_region))
    error_message = "Supply the actual Identity Center region."
  }
  validation {
    condition     = !startswith(var.identity_center_instance_arn, "arn:aws:sso:::instance/ins-") || var.identity_center_region == var.region
    error_message = "An account Identity Center instance must be in this application's Singapore region; verify the same account separately."
  }
}

variable "argocd_admin_identity" {
  type = object({
    type = string
    id   = string
  })
  description = "Verified Identity Center user/group ID for this proof's Argo administrator."
  validation {
    condition     = contains(["SSO_USER", "SSO_GROUP"], var.argocd_admin_identity.type) && can(regex("^([0-9a-f]{10}-)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.argocd_admin_identity.id))
    error_message = "Use a verified SSO_USER/SSO_GROUP identity ID, not a display name."
  }
}
