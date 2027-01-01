# OP.see: Phase 8 Report

Date: 2026-12-31. Status: **accepted by the owner on 2026-12-31, with the open points below. Technical validation done; repeated in full on 2026-12-31 after all corrections. OP.see also ran with the real GitHub Apps on the owner's laptop, up to the decision. The first real deployment, live messages through n8n, the setup test by another person, and the video are open.**

## Acceptance criteria

| | Component tests | Real cluster | With real GitHub |
|---|:-:|:-:|:-:|
| AC-1, 2, 3, 5, 6, 8, 9, 10, 12, 13 | Pass | Pass | Open |
| AC-4 webhooks ten times at once | Pass | – | Open |
| AC-7 n8n token | Pass | – | Open |
| AC-11 changed audit entry | Pass | – | – |
| AC-14 self-approval | Pass | – | Open |

**Separation of duties.** The approver in these tests is a second *test account*. This shows that the rule works. It is **not** an independent review by a second person.

**Shown with the real GitHub (2026-12-31, on the owner's laptop, reported by the owner):** sign-in; finding builds without webhooks; AC-1 up to the decision, for four signed builds; and unsigned builds blocked. A changed trusted commit was refused with the same real evidence in the workspace (AC-8). See the [Phase 3 report](PHASE_3_REPORT.md).

## Open: the first real deployment

**No version has been deployed with the real accounts yet.** The owner decided on 2026-12-31 not to use GitHub Codespaces for this, and the laptop does not have the memory for the cluster. So these parts are proven only with stand-ins, by 30 cluster tests and 16 n8n tests:

- `opsee-deployer` writes a digest to the real `opsee-gitops`
- Argo CD reads it and the real images run in the cluster
- Health check, rollback and drift with real versions
- A message from OP.see through n8n to Telegram

**The final run:** 196 component tests (95% coverage; the last seven were added after the complete run, and all component tests were repeated), 30 cluster tests, 16 n8n tests, 6 OpenTofu tests, 4 tests of the plan gate, 6 dashboard tests, the alert rules, and 60, 35 and 42 tests in the published repositories. All passed.

**Update 2027-01-01: the cluster and n8n tests now also run in GitHub Actions** ([integration.yml](../.github/workflows/integration.yml)), weekly and for every change that could break them. First complete results there: [30 of 30](https://github.com/Soham-o/opsee/actions/runs/53103018217) in 16 minutes, and [31 of 31](https://github.com/Soham-o/opsee/actions/runs/53103020634) in 18 minutes with the new test "a version that keeps crashing is taken back"; n8n 16 of 16. The same workflow rehearses the setup for the live deployment without keys. GitHub, signatures and scans are still stand-ins in the cluster tests. The [live deployment](runbooks/live-deployment.md), the independent security review and the installation by another person are still open.

## Failure simulation

Each part hung for at least 12 seconds during a release. It still accepted connections, which is harder than a clean stop.

<picture><source media="(prefers-color-scheme: dark)" srcset="images/charts/recovery-dark.svg"><img alt="Recovery times against the limit of 600 seconds" src="images/charts/recovery-light.svg"></picture>

| Part | Release finished, counted from its return |
|---|---|
| GitHub, Argo CD controller, server and repository server, Redis, worker | About 20 seconds each |
| Prometheus | About 10 seconds |
| PostgreSQL, stopped without warning | About 20 seconds |
| Worker killed during the commit | About 3 minutes. The limit is 10 minutes |

## Load

1,000 releases stored, one API process, two processor cores shared with the load generator. [All numbers](../verification/phase-8/load-results.json).

<picture><source media="(prefers-color-scheme: dark)" srcset="images/charts/speed-dark.svg"><img alt="Response times against their limits" src="images/charts/speed-light.svg"></picture>

| | 95th percentile | Target |
|---|---:|---:|
| Webhooks, 20 at once (334 per second) | 86 ms | 1,000 ms |
| Slowest read (release page data), 10 at once | 101 ms | 300 ms |
| Approval list, 10 at once | 95 ms | 300 ms |

Both charts are drawn from the stored results by [charts.py](../verification/phase-8/charts.py).

Checking all 12,667 audit entries took 0.08 seconds. The API used 94 MB.

## Backup

A backup made while OP.see was running was restored into an empty database. Row counts, newest audit hash and the whole chain were equal, the protection against deleting history was active, and every audit hash named in Git was present. See the [runbook](runbooks/backup.md).

## Security review

| Check | Result |
|---|---|
| Known vulnerabilities in Python packages (`pip-audit`) | None |
| Known vulnerabilities in dashboard packages (`npm audit`) | None |
| Secrets, personal details and author identity in all files and commits | 0 open findings, 1 known false alarm |
| Code against the security document | Three gaps found and closed: sign-in age for production decisions was 60 minutes instead of 30, refused sign-ins were not recorded, health addresses had no host list |

Threats that depend on the real GitHub Apps (T-1, T-2, T-14, T-15, T-21 to T-23) are covered by tests of the rules, not by a live attack. The permissions of both Apps were read back from GitHub and are the planned ones.

**This review was done by the same assistant that wrote the code.** Somebody independent should look at `access.py`, `deploy.py` and the workflows before real use.

## Requirements not reached or not shown

| Requirement | State |
|---|---|
| NFR-8, 8 GB limit | Measured in the cloud only. OP.see alone ran on the laptop; its memory was not recorded |
| NFR-9, new developer in 30 minutes | Not tested |
| FR-9.1, AI summaries (optional) | Not built. No AI is involved in any decision |
| 8.5, 8.6 setup test by another person, video | Open, for the owner |
