# OP.see: Phase 3 Report

Date: 2026-12-31. Status: **built and tested; not yet connected to GitHub.** The two GitHub Apps need the owner.

## What exists

The control plane: policy engine, both state machines, intake, evidence, approvals, rollback, API with every endpoint of the specification, worker, command line, dashboard, container image and Compose file.

## Results

| Check | Result |
|---|---|
| Tests on a real PostgreSQL 16 with the real job queue | 188 of 188 |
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

## Mistakes the tests found

| Mistake | Fix |
|---|---|
| The GitOps writer removed the file's last line break | Pattern corrected |
| **A Prometheus outage could have let a deployment succeed** | Without a complete measurement nothing succeeds |
| Jobs of a killed worker counted as running for ever | A job counts only while its worker shows signs of life |
| Three kinds of lost jobs were never looked for | Added, with a test for each |
| The approval page named the last *successful* version as running, not the one that really runs | It now shows what Git asks for, and says if that deployment failed |
| After a database crash the worker stopped working but its process stayed alive | It ends with an error, so that Compose restarts it |

## Different from the plan

- Plain SQL instead of an ORM ([ADR-018](TECHNOLOGY_DECISIONS.md)).
- Metrics have their own port.
- New answers: `403 recent_sign_in_required` and `428 if_match_missing`.
- `secrets_found` may be left out of a policy file and then means `block`.
- "Older safe version" is available in the API but has no button in the dashboard yet.

## Not proven

- Sign-in, webhooks and run data from the real GitHub. Tests use recorded shapes of its answers.
- `gh attestation verify` on our own images: no signature exists before the demo pull requests are merged.
- A real Trivy scan from the worker: the vulnerability database was not reachable. Trivy itself starts in the container.
- The image on its real Alpine base. It was built on a stand-in; for Alpine, all 46 Python packages were confirmed to exist.
