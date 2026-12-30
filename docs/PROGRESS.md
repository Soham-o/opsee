# OP.see: Progress

Last updated: 2026-12-30. Current phase: **2 waits for the owner's merges; 3 is being built.**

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
- [ ] `opsee-workflows` pull request merged (**owner**)
- [ ] 2.4 First signed evidence (**owner confirms, then merges**)
- [ ] 2.5 Our own evidence verified live (pending until the demo pull requests are merged)
- [ ] 2.5a Replacing evidence tried in a real run
- [ ] 2.7 Report sizes measured
- [ ] New required checks (**owner**)

## Later phases

- [ ] Phase 3: Release control plane
- [ ] Phase 4: n8n automation
- [ ] Phase 5: GitOps deployment
- [ ] Phase 6: Observability and recovery
- [ ] Phase 7: Infrastructure as Code
- [ ] Phase 8: Enterprise validation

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
