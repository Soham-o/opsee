# OP.see: Phase 7 Report

Date: 2026-12-31. Status: **written and tested; the live settings match the code. Nothing was applied.**

| Check | Result |
|---|---|
| `tofu test` with a replaced provider | 6 of 6 |
| Read-only plan against the four live rulesets, with `opsee-gitops` and the Phase 2 checks (2026-12-31) | **4 to import, 0 to add, 0 to change, 0 to destroy** |
| Names, visibility, merge settings, secret scanning of the four repositories, compared through the API | Equal, except that `opsee-gitops` has no description yet |
| Gate: no plan, not approved, another plan, changed file, deletion, second use | All refused; the approved plan is applied once |
| Rebuilding the cluster from Git | The same version ran again after about 12 seconds |
| Configuration scan (Trivy's built-in rules) | One finding: the repositories are public. This is the owner's decision |

**The plan found a difference that nobody had noticed:** `opsee-workflows` had no required check on `main`. The first version of the code claimed one. The checks were set on 2026-12-31, and `phase_2_checks` is now on by default to match.

**`opsee-gitops`** is described too: public, `main` protected like the others, required check `Charts and values`. The App `opsee-deployer` is the only exception, and only there; no person has one. The tests refuse a plan without the App's number, and a bypass anywhere else. The owner created the repository by hand, so OpenTofu takes it over like the others.

**Encrypted state.** The passphrase is a variable without a default. If it is lost, the state is lost; importing again rebuilds it.

## Not proven

- The plan for the repositories themselves. The assistant's connection may not read one of the settings that the provider asks for. The owner's first plan will also add `github_repository_vulnerability_alerts` for each repository, and the description of `opsee-gitops`: both are intended.

- An import that is really applied.
- `infra/cluster/up.sh` with k3d.
