# OP.see: Phase 3 Report

Date: 2026-12-31. Status: **built and tested; it judged our real, signed images correctly. It also ran on the owner's laptop with the real GitHub Apps and sign-in.**

## What exists

The control plane: policy engine, both state machines, intake, evidence, approvals, rollback, API with every endpoint of the specification, worker, command line, dashboard, container image and Compose file.

## Results

| Check | Result |
|---|---|
| Tests on a real PostgreSQL 16 with the real job queue | 196 of 196 |
| Coverage | 95% overall; policy engine and state machines 100% including branches |
| Random sequences of 16 kinds of events, 60 sequences per run | None reached a commit without the approvals the policy asked for |
| Every endpoint against 11 kinds of callers (more than 400 combinations) | Only the specified ones are let in |
| Specification and code | A test compares every path, access rule and idempotency mark |
| Dashboard | 6 tests; 8 pages in a real browser at two widths, no accessibility violation found by axe (WCAG 2.2 AA rules) |
| API and worker as real processes, signed in with the restricted database role | Pass |
| Container: user 10001, read-only, no capabilities, no network | Starts and answers |
| Types and lint | `mypy --strict` and `ruff` clean |

| Criterion | Shown by |
|---|---|
| AC-2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 13, 14 | `tests/`, with stand-ins for outside systems |
| AC-1, 2, 3, 5, 6, 8, 9, 10, 12, 13 again on a real cluster | [Phase 5 report](PHASE_5_REPORT.md) |

## Real builds, real signatures, real scan

On 2026-12-31 OP.see's own code judged the two images that GitHub had built and signed that morning ([script](../verification/phase-3/real_data.py), [result](../verification/phase-3/real-data.txt)).

| Part | How real |
|---|---|
| Runs, jobs, commits | Read live from GitHub's API by OP.see's reader. Only the App sign-in was replaced |
| Signatures | The genuine answers of `gh attestation verify` for our images. GitHub Actions ran OP.see's exact command, because the signature service cannot be reached from the workspace |
| Vulnerability scan | Genuine reports of Trivy 0.77.0 with the vulnerability database of that day, collected in the same way |

| Case | `payments` | `orders` |
|---|---|---|
| As it is | Six kinds of evidence verified, 9 of 9 rules pass, **eligible** | The same |
| The trusted workflow commit differs in one digit | Five kinds invalid, **blocked** | The same |

## First real run, on the owner's laptop

2026-12-31, OP.see alone: database, API and worker from the real image, no cluster, no n8n. The owner ran it by the [first test](runbooks/first-test.md) and reported these results; the assistant did not see the run.

| Part | Result |
|---|---|
| `tools/check_keys.py` | Both Apps and the sign-in are accepted by GitHub. Permissions and repositories are exactly the planned ones |
| Sign-in through the real OAuth App | Pass |
| The worker found the builds by itself, as `opsee-reader` | 6 builds of 2 services |
| `gh` and Trivy in the worker, against the internet | Pass, for all 6 |
| 4 signed builds: `orders` 2 and 3, `payments` 2 and 3 | 6 of 6 kinds of evidence, 9 of 9 rules, **eligible** |
| 2 unsigned builds from Phase 1: `orders` 1, `payments` 1 | 1 of 6 kinds of evidence, **blocked** |

The scan of the old `orders` image showed 54 high and 23 unrated findings. On 2026-12-30 it was 53 and 42. The vulnerability database is updated all the time, which probably explains this; it was not examined.

Nothing was deployed and nothing was written to `opsee-gitops`. The memory in use was not recorded.

The [pictures of the dashboard](images/dashboard/eligible.png) were taken in the workspace on 2026-12-31 with the same genuine evidence. For the [blocked release](images/dashboard/blocked.png), the workflow commit was revoked through the API before `orders` was judged.

**What the scan does not see.** Trivy found nothing in both images, but it says nothing about the Python interpreter, where Grype finds 11 medium and 4 low entries in CI. Grype stays in CI for v1. **The owner decided to add it to OP.see after v1**, because a serious finding in Python that becomes known after the build would not be noticed in a running version ([ADR-024](TECHNOLOGY_DECISIONS.md)).

**Space:** the scanner's database needs about 1.9 GB on disk.

## Mistakes the tests found

| Mistake | Fix |
|---|---|
| The GitOps writer removed the file's last line break | Pattern corrected |
| **A Prometheus outage could have let a deployment succeed** | Without a complete measurement nothing succeeds |
| Jobs of a killed worker counted as running for ever | A job counts only while its worker shows signs of life |
| Three kinds of lost jobs were never looked for | Added, with a test for each |
| The approval page named the last *successful* version as running, not the one that really runs | It now shows what Git asks for, and says if that deployment failed |
| After a database crash the worker stopped working but its process stayed alive | It ends with an error, so that Compose restarts it |
| Genuine signatures of our own images were refused, because `gh` was not told who signs | The signing workflow is named ([Phase 2 report](PHASE_2_REPORT.md)) |

## Different from the plan

- Plain SQL instead of an ORM ([ADR-018](TECHNOLOGY_DECISIONS.md)).
- Metrics have their own port.
- New answers: `403 recent_sign_in_required` and `428 if_match_missing`.
- `secrets_found` may be left out of a policy file and then means `block`.
- "Older safe version" is available in the API but has no button in the dashboard yet.

## Not proven

- Webhooks from the real GitHub. They are switched off on purpose; OP.see looks at GitHub every two minutes.
- A write by `opsee-deployer`. It belongs to the first real deployment ([Phase 8 report](PHASE_8_REPORT.md)).
