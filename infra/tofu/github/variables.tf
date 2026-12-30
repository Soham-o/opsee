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
  default     = false
  description = "Require the checks added in Phase 2. Switch on only after the pull requests that add them are merged, or nothing can be merged any more."
}

variable "create_gitops_repository" {
  type        = bool
  default     = false
  description = "Create opsee-gitops. Needs the owner's approval."
}

variable "deployer_app_id" {
  type        = number
  default     = null
  description = "GitHub App ID of opsee-deployer. It may write image digests to opsee-gitops without a pull request."
}

variable "import_existing" {
  type        = bool
  default     = true
  description = "Take over what exists. Tests switch it off, because OpenTofu 1.13 cannot import from a replaced provider."
}
