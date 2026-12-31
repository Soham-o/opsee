# These exist already. OpenTofu takes them over instead of creating them again.
import {
  for_each = var.import_existing ? toset(concat(["opsee-workflows", "opsee-demo-payments", "opsee-demo-orders"], local.gitops_exists ? ["opsee-gitops"] : [])) : toset([])
  to       = github_repository.this[each.key]
  id       = each.key
}

import {
  for_each = var.import_existing ? merge({
    opsee-workflows     = 30902567
    opsee-demo-payments = 30902747
    opsee-demo-orders   = 30902939
  }, local.gitops_exists ? { opsee-gitops = var.gitops_ruleset_id } : {}) : {}
  to = github_repository_ruleset.main[each.key]
  id = "${each.key}:${each.value}"
}
