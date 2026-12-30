# These exist already. OpenTofu takes them over instead of creating them again.
import {
  for_each = var.import_existing ? toset(["opsee-workflows", "opsee-demo-payments", "opsee-demo-orders"]) : toset([])
  to       = github_repository.this[each.key]
  id       = each.key
}

import {
  for_each = var.import_existing ? {
    opsee-workflows     = 30902567
    opsee-demo-payments = 30902747
    opsee-demo-orders   = 30902939
  } : {}
  to = github_repository_ruleset.main[each.key]
  id = "${each.key}:${each.value}"
}
