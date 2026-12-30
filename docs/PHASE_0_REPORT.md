# OP.see: Phase 0 Final Review Report

Date: 2026-12-30. Status: **closed.** The owner directed work to continue to the next phase and supplied the laptop results on 2026-12-30. The text below is the report as reviewed; later results are in [PHASE_1_REPORT.md](PHASE_1_REPORT.md) and section 4.4 of the [infrastructure document](INFRASTRUCTURE_AND_HOSTING.md).

## 1. Summary

The architecture is accepted by the owner: PostgreSQL and Procrastinate, evidence verified by OP.see, approvals made in OP.see, and reconciliation alongside webhooks. This revision applies the owner's four decisions and five corrections. One item is still open: the laptop readiness results.

## 2. Owner decisions

| Decision | What changed | Where |
|---|---|---|
| **Q1** Public repositories, with conditions | Publication gate: history scan, synthetic data, log and artifact review. Creating repositories still needs separate approval | Security 11; Plan 1.2, 8.6 |
| **Q2** Hybrid approval | Refused by default. Allowed only with a demonstration policy *and* a server setting, and labelled everywhere. Independent GitHub approver supported | ADR-010; Architecture 6; AC-14 |
| **Q3** No rollback to a known critical vulnerability | Rollback gate, critical `rollback_blocked` incident with a reason, and a required human recovery decision. No waivers | ADR-014; Architecture 6; AC-13 |
| **Q4** PostgreSQL and Procrastinate | Confirmed. `JobQueue` interface kept; no Redis | ADR-003 |

Q1's answer had no heading in the review. It was read as acceptance with conditions, and the owner was told so before the documents were changed.

## 3. Corrections

| # | Correction | Result |
|---|---|---|
| 1 | Role levels | Platform administrator is platform-level; the four other roles are team-level. The database refuses approvals and recovery decisions from an administrator without the team role |
| 2 | Rollback target constraints | Composite foreign keys require the same service and environment. A trigger requires a past success, a different artifact, and that the rollback deploys exactly its target. Automatic rollback can use only the target shown at approval |
| 3 | Consistent rollback policy | Updated in all affected documents. The consistency script now checks it |
| 4 | Reproducible tests | `verification/phase-0` holds scripts, commands and output. The first run is kept under the tag `phase-0-initial` |
| 5 | Reusable workflow trust | See below |

**Correction 5 found a real gap.** GitHub lets *any* repository call a reusable workflow in a public repository, and there is no setting to limit callers. The first design named the signer check as the control and did not address this. OP.see now accepts evidence only from registered repositories, signed by a reviewed commit of the trusted workflow, for the exact source commit, branch and image digest. This was checked against documentation, **not yet with live signatures**. That test is task 2.5.

## 4. Test results

Both runs were repeated from a fresh clone of the repository.

| Check | First report | This revision |
|---|---|---|
| Schema loads in PostgreSQL 16 | 28 tables | 30 tables |
| Operations that must be refused | 16 of 16 | 45 of 45 |
| Operations that must be accepted | 7 of 7 | 18 of 18 |
| Audit tamper checks | 2 of 2 | 2 of 2 |
| Queue checks | 3 of 3 | 3 of 3 |
| Consistency checks | 36 of 36 | 45 of 45 |
| Secret scan of local Git history (one of the two tools the publication gate asks for) | Not run | 1 finding, reviewed: a false alarm on a sentence that explains the `secrets_found` policy key |

These run in a temporary cloud workspace with PostgreSQL 16, not on the laptop. They test the design: the schema, the queue library and the documents. No application code exists yet.

**Defects found and fixed in this revision**

1. A production deployment could be queued with a verdict made for another gate or environment. Verdicts are now tied to both.
2. If a policy said production needed no approval, the database allowed it. Production promotion now always needs one.
3. The database did not check the approver's role or detect self-approval. It now does both, and ignores what the caller claims.
4. An approval's expiry could be extended after it was granted. Its scope is now fixed.
5. The reusable workflow accepted any caller, as described above.

## 5. Choices made while applying the decisions

Please object if any of these is not what you intended.

1. **A target that cannot be scanned recently enough is treated as unsafe.** You ruled out versions "currently known" to be vulnerable; this covers the case where current knowledge is missing.
2. **The rollback rule covers requested rollbacks and all three environments**, not only automatic ones in production.
3. **`critical_vulnerabilities` accepts only `block`, and `production_approval` only `required`.** Otherwise a softer policy version would be a waiver by another name.
4. **Requesting a deployment counts as involvement.** Someone who requests a production deployment cannot also approve it under the standard policy. In a two-person team, one requests and the other approves.

## 6. Still open

| Item | Who | Needed before |
|---|---|---|
| Laptop readiness results (infrastructure document, section 4.4) | Owner runs the commands | Phase 1 |
| Live test of forged attestations | Phase 2 | Phase 3 |
| Real memory use, and Argo CD on this laptop | Phase 5, task 5.1 | Rest of Phase 5 |
| Signature checking in n8n Community | Phase 4, task 4.2 | Rest of Phase 4 |
| Independent release manager for the demonstration | Owner | Phase 8 |

## 7. What needs your approval

1. Acceptance of Phase 0.
2. Authorisation to start Phase 1, as local work only.
3. Separately, and later: creating the GitHub repositories, after the publication gate passes.

Nothing has been pushed, published, deployed or created outside the local repository. The changes are on the branch `phase-0-owner-review`; compare them with `git diff phase-0-initial..phase-0-owner-review -- docs`.
