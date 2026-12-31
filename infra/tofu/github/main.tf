locals {
  actions = 15368 # GitHub Actions. A check with the same name from another app does not count

  published = {
    opsee-workflows = {
      description = "Trusted build workflow for the OP.see demo services"
      checks      = var.phase_2_checks ? ["Lint and test", "Policy self-test"] : []
      bypass      = null
    }
    opsee-demo-payments = {
      description = "Demo payment service released by OP.see. Synthetic data only"
      checks      = concat(local.demo_checks, var.phase_2_checks ? ["release-build / Scan and policy"] : [])
      bypass      = null
    }
    opsee-demo-orders = {
      description = "Demo order service released by OP.see. Synthetic data only"
      checks      = concat(local.demo_checks, var.phase_2_checks ? ["release-build / Scan and policy"] : [])
      bypass      = null
    }
  }
  demo_checks = ["release-build / Check request", "release-build / Lint, types and tests", "release-build / Build and start image"]

  planned = var.manage_gitops ? {
    opsee-gitops = {
      description = "Desired state of the OP.see demo environments"
      checks      = ["Charts and values"]
      bypass      = var.deployer_app_id
    }
  } : {}

  gitops_exists = var.manage_gitops && var.gitops_ruleset_id != null

  repositories = merge(local.published, local.planned)
}

resource "github_repository" "this" {
  for_each = local.repositories

  name                   = each.key
  description            = each.value.description
  visibility             = "public"
  has_issues             = true
  has_projects           = true
  has_wiki               = true
  allow_merge_commit     = true
  allow_squash_merge     = true
  allow_rebase_merge     = true
  delete_branch_on_merge = false

  security_and_analysis {
    secret_scanning { status = "enabled" }
    secret_scanning_push_protection { status = "enabled" }
  }

  lifecycle {
    prevent_destroy = true # losing a repository also loses the evidence that points at it
    # Only visible to an administrator. Managed settings are the ones above.
    ignore_changes = [auto_init, archive_on_destroy, ignore_vulnerability_alerts_during_read]
  }
}

# Dependabot alerts. New: the first plan shows them as additions.
resource "github_repository_vulnerability_alerts" "this" {
  for_each = local.repositories

  repository = github_repository.this[each.key].name
  enabled    = true
}

resource "github_repository_ruleset" "main" {
  for_each = local.repositories

  name        = "Protect main"
  repository  = github_repository.this[each.key].name
  target      = "branch"
  enforcement = "active"

  conditions {
    ref_name {
      include = ["~DEFAULT_BRANCH"]
      exclude = []
    }
  }

  dynamic "bypass_actors" {
    for_each = each.value.bypass == null ? [] : [each.value.bypass]
    content {
      actor_id    = bypass_actors.value
      actor_type  = "Integration"
      bypass_mode = "always"
    }
  }

  rules {
    deletion         = true
    non_fast_forward = true

    pull_request {
      required_approving_review_count = 0 # one person works here; a second account would only pretend
    }

    dynamic "required_status_checks" {
      for_each = length(each.value.checks) == 0 ? [] : [each.value.checks]
      content {
        dynamic "required_check" {
          for_each = required_status_checks.value
          content {
            context        = required_check.value
            integration_id = local.actions
          }
        }
      }
    }
  }

  lifecycle {
    prevent_destroy = true

    precondition {
      condition     = each.key != "opsee-gitops" || each.value.bypass != null
      error_message = "Set deployer_app_id, or OP.see could not write a single digest to opsee-gitops."
    }
  }
}
