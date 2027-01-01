# OP.see: Progress

Last updated: 2026-12-31. **All phases are accepted by the owner, and `opsee` is published. Still open, and accepted as open: the first real deployment, live messages through n8n, and the points marked "Open" below.**

## Phase 0: Architecture and infrastructure planning

- [x] Research, eight documents, first report
- [x] Owner review received
- [x] Q1: public repositories accepted in principle; publication gate added
- [x] Q2: self-approval off by default; labelled demonstration mode; independent approver supported
- [x] Q3: rollback to a version with a known critical vulnerability blocked; recovery decision required
- [x] Q4: PostgreSQL and Procrastinate confirmed; `JobQueue` interface kept; no Redis
- [x] Correction 1: platform-level and team-level roles separated
- [x] Correction 2: rollback target constraints added and tested
- [x] Correction 3: rollback policy consistent across documents, checked by script
- [x] Correction 4: test scripts, commands and results stored in `verification/phase-0`
- [x] Correction 5: reusable workflow trust model checked against documentation and tightened
- [x] Laptop readiness results recorded; Docker engine version still open
- [x] Phase 0 closed: the owner directed work to continue
- [x] Phase 1 authorised as local work only

## Phase 1: Demo applications and CI

- [x] 1.1 Laptop readiness
- [x] 1.2 Publication gate checks run
- [x] 1.2 Owner decisions from the gate: history rewritten, MIT licence added
- [x] 1.2 Three public repositories created with approval
- [x] 1.3 `payments`
- [x] 1.4 `orders`, with timeout and clear failure
- [x] 1.4a Synthetic data generator
- [x] 1.5 Fault switch
- [x] 1.6 Dockerfiles; tested with a stand-in base image
- [x] 1.6 First build with the real pinned base image (CI)
- [x] 1.7 Reusable workflow written; its shell steps tested
- [x] 1.7 First real runs passed; two images published by digest; pull request did not publish
- [x] 1.8 Workflows linted
- [x] 1.8 `main` protected in all three repositories
- [x] **Phase 1 accepted by the project owner** (2026-12-30)

## Phase 2: Security and artifact evidence

- [x] Failing test blocks the image and the merge, shown live
- [x] 2.8 The 42 unknown findings identified
- [x] 2.9 Base images compared; waiver design proposed
- [x] 2.9 Base image chosen by the owner: alpine. Result: 0 critical, 0 high, 0 unrated
- [x] 2.9a Python interpreter covered by a second scanner (Grype)
- [x] 2.2, 2.3 Scan, policy and SBOM written; shown live on pull requests
- [x] 2.6 Deliberately vulnerable image blocked in CI, never published
- [x] 2.10 Workflow lint written
- [x] `opsee-workflows` pull request merged
- [x] 2.4 First signed evidence, both services
- [x] 2.5 Our own evidence verified live, with the corrected script
- [x] 2.5 Correction merged; check passes from `main`
- [x] 2.10a Grype digest confirmed by a second source
- [ ] 2.5a Replacing evidence tried in a real run
- [ ] 2.7 Report sizes measured
- [x] New required checks set and read back
- [x] **Phase 2 accepted by the project owner** (2026-12-31)

## Phases 3 to 8: accepted by the owner

Unless a line says otherwise, everything below ran in a cloud workspace or in GitHub Actions. "Open" means that it needs the owner, a real account or the laptop.

- [x] **Phase 3** Control plane, API, worker, dashboard, container ([report](PHASE_3_REPORT.md))
  - [x] Real builds, signatures and scans judged correctly by OP.see's own code
  - [x] `opsee-reader` App and OAuth App created by the owner
  - [x] First start with the real Apps and sign-in on the owner's laptop: 4 signed builds eligible, 2 unsigned blocked
  - [x] Grype decided by the owner: CI only for v1, inside OP.see later (ADR-024)
- [x] **Phase 4** Eight n8n workflows, tested in a real n8n ([report](PHASE_4_REPORT.md))
  - [x] Set up from Docker Compose with `make messages`; bot created by the owner
  - [x] The bot delivers a direct test message
  - [ ] Open: first message through n8n
- [x] **Phase 5** Chart, Argo CD, network and image rules, rollback, drift, tested on a real disposable cluster ([report](PHASE_5_REPORT.md))
  - [x] `opsee-gitops` published and protected; `opsee-deployer` App created by the owner
  - [ ] Open: **first real deployment** (write by `opsee-deployer`, Argo CD, k3d). Steps: [live-deployment.md](runbooks/live-deployment.md)
  - [x] Setup for it rehearsed on a fresh machine in GitHub Actions. This found three faults that would have stopped it: k3d refused the port settings, OP.see could not reach the cluster on Linux, and the network rules refused the health check
- [x] **Phase 6** Metrics, alerts, traces, health per version ([report](PHASE_6_REPORT.md))
  - [x] Memory metric in the published services
  - [x] Data for every dashboard panel confirmed in a real Prometheus
  - [x] Both dashboards looked at in the real Grafana 13.4.0; OP.see's own page with sample numbers
- [x] **Phase 7** GitHub settings as code, plan gate ([report](PHASE_7_REPORT.md))
  - [x] Live rulesets of all four repositories equal the code
  - [ ] Open: import and apply
- [x] **Phase 8** Acceptance, failure, load, backup and security tests with stand-ins ([report](PHASE_8_REPORT.md))
  - [ ] Open: everything after the decision with real accounts, setup test by another person, video

**Closed, not needed:** archiving the old `vulnerability-report` artifact. All 42 unrated findings were reproduced and named on the same base image ([Phase 2 report](PHASE_2_REPORT.md)), and both services left that base image.

**After v1:** Grype inside OP.see's worker, so that interpreter findings that become known after a build are noticed (ADR-024).

- [x] **Phases 3 to 8 accepted by the project owner** (2026-12-31), with the open points above. The acceptance is the owner's own decision, not an independent review.

## Log

| Date | Entry |
|---|---|
| 2026-12-30 | Phase 0 documents written and checked (tag `phase-0-initial`) |
| 2026-12-30 | Owner decisions and corrections applied (branch `phase-0-owner-review`). Local Git repository only; nothing pushed, created or published |
| 2026-12-30 | Laptop results recorded. Phase 1 code written and tested in a cloud workspace (branch `phase-1-demo-apps`). Nothing pushed or published |
| 2026-12-30 | Publication gate run: no secrets; personal details and authorship need a history rewrite ([PUBLICATION_GATE.md](PUBLICATION_GATE.md)) |
| 2026-12-30 | History rewritten before publication: owner as author, personal details removed. MIT licence added |
| 2026-12-30 | `opsee-workflows`, `opsee-demo-payments` and `opsee-demo-orders` published. First CI runs passed. Base image: 0 critical, 53 high, 42 unrated ([PHASE_1_REPORT.md](PHASE_1_REPORT.md)) |
| 2026-12-30 | `main` protected in the three published repositories, read back and compared with the stored definitions. Owner decided: unknown severity needs approval |
| 2026-12-30 | Phase 1 accepted. Backup of the original history deleted at the owner's request |
| 2026-12-30 | Phase 2 started with standing approval. Failing-test proof and base image comparison done; scanning, signing and verification written; three pull requests open ([PHASE_2_REPORT.md](PHASE_2_REPORT.md)) |
| 2026-12-31 | Alpine chosen; demo pull requests show 0 critical, high and unrated findings. Phases 3 to 8 built and tested in the cloud on separate commits (branch `phase-3-control-plane`). Nothing merged, signed, published or applied |
| 2026-12-31 | Three pull requests merged; first public signatures; live check found and corrected a fault in our own check; required checks set. `opsee` synchronised once to the laptop ([PHASE_2_REPORT.md](PHASE_2_REPORT.md)) |
| 2026-12-31 | Phase 2 accepted and closed: check merged and passing from `main`, new images with the memory metric, Grype digest confirmed. Setup guide written out step by step |
| 2026-12-31 | `opsee-gitops` published and protected. OP.see judged the real signed images. n8n set up from Compose. All live rulesets equal the OpenTofu code. Complete test suite repeated |
| 2026-12-31 | Dashboards looked at in the real Grafana, one axis corrected. Before the first real start: OP.see now looks back seven days instead of one, the example no longer deploys by itself, and `tools/check_keys.py` tests the keys without Docker |
| 2026-12-31 | First real run on the owner's laptop, without a cluster: keys, sign-in, six real builds judged as expected. First Dependabot update of `orders` merged and its signed image checked from `main`. Codespaces declined; the first real deployment stays open |
| 2026-12-31 | **Phases 3 to 8 accepted by the owner.** `opsee` published; first CI run green; `main` protected ([PUBLICATION_GATE.md](PUBLICATION_GATE.md), section 7) |
| 2026-12-31 | Public pages of all five repositories: common navigation, diagrams, real pictures of the dashboard, charts drawn from the stored results |
