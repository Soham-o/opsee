# Runs without GitHub: the provider is replaced.
mock_provider "github" {}

variables {
  state_passphrase = "only-for-tests-0123456789"
  import_existing  = false
}

run "main_is_protected_everywhere" {
  command = plan

  assert {
    condition     = length(github_repository_ruleset.main) == 4
    error_message = "Every repository needs its ruleset."
  }
  assert {
    condition = alltrue([for r in github_repository_ruleset.main :
      r.enforcement == "active" && r.rules[0].deletion && r.rules[0].non_fast_forward && length(r.rules[0].pull_request) == 1
    ])
    error_message = "Nobody may bypass the protection of main."
  }
  assert {
    condition     = alltrue([for r in github_repository_ruleset.main : alltrue(flatten([for s in r.rules[0].required_status_checks : [for c in s.required_check : c.integration_id == 15368]]))])
    error_message = "A check counts only if GitHub Actions reported it."
  }
}

run "phase_2_adds_checks_and_removes_none" {
  command = plan
  variables {
    phase_2_checks = true
  }

  assert {
    condition = toset([for c in github_repository_ruleset.main["opsee-demo-orders"].rules[0].required_status_checks[0].required_check : c.context]) == toset([
      "release-build / Check request", "release-build / Lint, types and tests", "release-build / Build and start image", "release-build / Scan and policy"
    ])
    error_message = "The demo services need all four checks."
  }
}

run "gitops_needs_the_deployer" {
  command = plan
  variables {
    deployer_app_id = null
  }
  expect_failures = [github_repository_ruleset.main["opsee-gitops"]]
}

run "gitops_lets_only_the_deployer_through" {
  command = plan
  variables {
    deployer_app_id = 12345
  }

  assert {
    condition     = [for a in github_repository_ruleset.main["opsee-gitops"].bypass_actors : [a.actor_id, a.actor_type]] == [[12345, "Integration"]]
    error_message = "Exactly one App may write without a pull request."
  }
  assert {
    condition = alltrue([
      github_repository.this["opsee-gitops"].visibility == "public",
      github_repository_ruleset.main["opsee-gitops"].enforcement == "active",
      github_repository_ruleset.main["opsee-gitops"].rules[0].deletion,
      github_repository_ruleset.main["opsee-gitops"].rules[0].non_fast_forward,
      github_repository_ruleset.main["opsee-gitops"].rules[0].pull_request[0].required_approving_review_count == 0,
    ])
    error_message = "opsee-gitops is protected like the others."
  }
  assert {
    condition     = [for c in github_repository_ruleset.main["opsee-gitops"].rules[0].required_status_checks[0].required_check : [c.context, tostring(c.integration_id)]] == [["Charts and values", "15368"]]
    error_message = "Only a pull request with valid charts and values may be merged."
  }
  assert {
    condition     = alltrue([for name, r in github_repository_ruleset.main : length(r.bypass_actors) == 0 if name != "opsee-gitops"])
    error_message = "The App has no exception anywhere else."
  }
}

run "an_app_id_must_be_a_positive_number" {
  command = plan
  variables {
    deployer_app_id = -1
  }
  expect_failures = [var.deployer_app_id]
}

run "a_short_passphrase_is_refused" {
  command = plan
  variables {
    state_passphrase = "short"
  }
  expect_failures = [var.state_passphrase]
}
