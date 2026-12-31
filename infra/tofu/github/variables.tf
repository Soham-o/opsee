variable "state_passphrase" {
  type        = string
  sensitive   = true
  description = "Encrypts the state and every saved plan. At least 24 characters, kept in a password manager. Without it the state is lost."

  validation {
    condition     = length(var.state_passphrase) >= 24
    error_message = "Use at least 24 characters."
  }
}

variable "phase_2_checks" {
  type        = bool
  default     = true
  description = "Require the checks added in Phase 2. On since 2026-12-31, when they were set on GitHub. A new copy of the project switches it off until the workflows that report them are merged."
}

variable "manage_gitops" {
  type        = bool
  default     = true
  description = "Include opsee-gitops and the protection of its main branch. The owner created the repository by hand on 2026-12-31; gitops_ruleset_id takes it over."
}

variable "gitops_ruleset_id" {
  type        = number
  default     = 30947633
  description = "Number of the ruleset \"Protect main\" in opsee-gitops, once it exists. OpenTofu then takes over the repository and the ruleset instead of creating them."
}

variable "deployer_app_id" {
  type        = number
  default     = 6476200 # public, like every App ID
  description = "GitHub App ID of opsee-deployer. It may write image digests to opsee-gitops without a pull request. No person may."

  validation {
    condition     = var.deployer_app_id == null || try(var.deployer_app_id > 0, false)
    error_message = "This is the App ID, a positive number."
  }
}

variable "import_existing" {
  type        = bool
  default     = true
  description = "Take over what exists. Tests switch it off, because OpenTofu 1.13 cannot import from a replaced provider."
}
