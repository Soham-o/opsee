# OP.see: Phase 8 Report

Date: 2026-12-31. Status: **technical validation done; repeated in full on 2026-12-31 after all corrections. The run with the real GitHub Apps, the setup test by another person, the video and publication are open.**

## Acceptance criteria

| | Component tests | Real cluster | With real GitHub |
|---|:-:|:-:|:-:|
| AC-1, 2, 3, 5, 6, 8, 9, 10, 12, 13 | Pass | Pass | Open |
| AC-4 webhooks ten times at once | Pass | – | Open |
| AC-7 n8n token | Pass | – | Open |
| AC-11 changed audit entry | Pass | – | – |
| AC-14 self-approval | Pass | – | Open |

**Separation of duties.** The approver in these tests is a second *test account*. This shows that the rule works. It is **not** an independent review by a second person.

**Partly shown with real GitHub data:** a real build of each service was read, checked and judged by OP.see's own code, and refused when the trusted commit was changed (AC-1 up to the decision, AC-8). See the [Phase 3 report](PHASE_3_REPORT.md).

**The final run:** 192 component tests (189 in the complete run, three added after it) (95% coverage), 30 cluster tests, 16 n8n tests, 6 OpenTofu tests, 4 tests of the plan gate, 6 dashboard tests, the alert rules, and 60, 35 and 42 tests in the published repositories. All passed.

## Failure simulation

Each part hung for at least 12 seconds during a release. It still accepted connections, which is harder than a clean stop.

| Part | Release finished, counted from its return |
|---|---|
| GitHub, Argo CD controller, server and repository server, Redis, worker | About 20 seconds each |
| Prometheus | About 10 seconds |
| PostgreSQL, stopped without warning | About 20 seconds |
| Worker killed during the commit | About 3 minutes. The limit is 10 minutes |

## Load

1,000 releases stored, one API process, two processor cores shared with the load generator. [All numbers](../verification/phase-8/load-results.json).

| | 95th percentile | Target |
|---|---:|---:|
| Webhooks, 20 at once (334 per second) | 86 ms | 1,000 ms |
| Slowest read (release page data), 10 at once | 101 ms | 300 ms |
| Approval list, 10 at once | 95 ms | 300 ms |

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

Threats that depend on the real GitHub Apps (T-1, T-2, T-14, T-15, T-21 to T-23) are covered by tests of the rules, not by a live attempt.

**This review was done by the same assistant that wrote the code.** Somebody independent should look at `access.py`, `deploy.py` and the workflows before real use.

## Requirements not reached or not shown

| Requirement | State |
|---|---|
| NFR-8, 8 GB limit | Measured in the cloud only |
| NFR-9, new developer in 30 minutes | Not tested |
| FR-9.1, AI summaries (optional) | Not built. No AI is involved in any decision |
| 8.5, 8.6 setup test, video, portfolio page | Open, for the owner |
