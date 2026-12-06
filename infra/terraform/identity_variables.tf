variable "operator_role_arn" {
  type        = string
  description = "Existing approved same-account role for explicit cluster bootstrap and cleanup; never the image publisher."
  validation {
    condition     = can(regex("^arn:aws:iam::${var.account_id}:role/[A-Za-z0-9_+=,.@/-]+$", var.operator_role_arn))
    error_message = "The operator must be an explicit IAM role in the approved account."
  }
  validation {
    condition = !contains([
      for suffix in ["cluster", "node", "argocd", "api", "worker", "image-push"] :
      "arn:aws:iam::${var.account_id}:role/${var.deployment_id}-${suffix}"
    ], var.operator_role_arn)
    error_message = "The operator must be a separate existing role, never an infrastructure/workload/image-publisher role created by this stack."
  }
}

variable "identity_center_instance_arn" {
  type        = string
  description = "Existing verified IAM Identity Center instance, separate from application Cognito."
  validation {
    condition     = can(regex("^arn:aws:sso:::instance/(sso)?ins-[a-zA-Z0-9-]+$", var.identity_center_instance_arn))
    error_message = "Supply the verified Identity Center instance ARN."
  }
}

variable "identity_center_region" {
  type        = string
  description = "Verified Identity Center region; account instances must share this application's region."
  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[0-9]$", var.identity_center_region))
    error_message = "Supply the actual Identity Center region."
  }
  validation {
    condition     = !startswith(var.identity_center_instance_arn, "arn:aws:sso:::instance/ins-") || var.identity_center_region == var.region
    error_message = "An account Identity Center instance must be in Singapore; verify account ownership separately."
  }
}

variable "argocd_admin_identity" {
  type        = object({ type = string, id = string })
  description = "Verified Identity Center group/user ID for managed Argo CD administration, not a display name."
  validation {
    condition     = contains(["SSO_USER", "SSO_GROUP"], var.argocd_admin_identity.type) && can(regex("^([0-9a-f]{10}-)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.argocd_admin_identity.id))
    error_message = "Supply a verified SSO_USER or SSO_GROUP identity ID."
  }
}

variable "application_s3_prefixes" {
  type = object({
    api_read     = string
    worker_read  = string
    worker_write = string
  })
  description = "Explicit document read prefixes and a separate worker artifact write prefix; paths end in / and never contain IAM wildcards."
  validation {
    condition = alltrue([for prefix in values(var.application_s3_prefixes) :
      can(regex("^synthetic/[a-z0-9][a-z0-9/_-]{0,127}/$", prefix)) && !strcontains(prefix, "//")
    ])
    error_message = "Use bounded literal synthetic/ sub-prefixes ending in /, without wildcards or repeated separators."
  }
  validation {
    condition = alltrue([for prefix in [var.application_s3_prefixes.api_read, var.application_s3_prefixes.worker_read] :
      !startswith(prefix, var.application_s3_prefixes.worker_write) && !startswith(var.application_s3_prefixes.worker_write, prefix)
    ])
    error_message = "The worker write prefix must not overlap either read-only evidence prefix."
  }
}

variable "github_oidc" {
  type = object({
    observed_subject      = string
    observed_audience     = string
    repository            = string
    repository_id         = string
    repository_owner_id   = string
    environment           = string
    ref                   = string
    observation_reference = string
    existing_provider_arn = optional(string)
  })
  default     = null
  nullable    = true
  description = "Sanitized actually observed GitHub token claims and evidence reference. Null creates no GitHub role/provider. No JWT, secret or fabricated identity belongs here."
  validation {
    condition = var.github_oidc == null ? true : (
      var.github_oidc.observed_audience == "sts.amazonaws.com" &&
      can(regex("^repo:[^*?\\s]{1,500}$", var.github_oidc.observed_subject)) &&
      can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_oidc.repository)) &&
      can(regex("^[1-9][0-9]{0,19}$", var.github_oidc.repository_id)) &&
      can(regex("^[1-9][0-9]{0,19}$", var.github_oidc.repository_owner_id)) &&
      can(regex("^[A-Za-z0-9_.:-]{1,100}$", var.github_oidc.environment)) &&
      can(regex("^refs/heads/[A-Za-z0-9_./-]+$", var.github_oidc.ref)) &&
      length(trimspace(var.github_oidc.observation_reference)) >= 8
    )
    error_message = "Require exact wildcard-free observed claims, immutable numeric IDs, a protected environment, branch ref and evidence reference."
  }
  validation {
    condition = var.github_oidc == null ? true : (
      endswith(var.github_oidc.observed_subject, ":environment:${replace(var.github_oidc.environment, ":", "%3A")}") &&
      contains([
        "repo:${var.github_oidc.repository}:environment:${replace(var.github_oidc.environment, ":", "%3A")}",
        "repo:${split("/", var.github_oidc.repository)[0]}@${var.github_oidc.repository_owner_id}/${try(split("/", var.github_oidc.repository)[1], "invalid")}@${var.github_oidc.repository_id}:environment:${replace(var.github_oidc.environment, ":", "%3A")}",
      ], var.github_oidc.observed_subject)
    )
    error_message = "Use the actual legacy or immutable-ID environment subject matching the explicit repository/IDs. Custom subject formats need a separate reviewed change."
  }
  validation {
    condition = var.github_oidc == null ? true : (
      var.github_oidc.existing_provider_arn == null ? true :
      var.github_oidc.existing_provider_arn == "arn:aws:iam::${var.account_id}:oidc-provider/token.actions.githubusercontent.com"
    )
    error_message = "An existing GitHub provider must be the exact same-account public GitHub issuer."
  }
}
