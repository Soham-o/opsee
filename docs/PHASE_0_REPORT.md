# OP.see: Phase 0 Completion Report

Date: 2026-12-30. Status: **complete and awaiting your review.** Phase 1 has not started.

## 1. Result

The project is feasible on your laptop, at no cost and without a payment card. The recommended setup runs OP.see locally and uses GitHub for CI, images and signing.

The proposed architecture was sound in outline. Review changed it in four important ways:

| Change | Reason |
|---|---|
| PostgreSQL replaces Redis and Celery as the queue | Release state and the next job are saved together, so a crash cannot separate them |
| OP.see checks evidence itself | A team can edit its own pipeline, so its green check is not proof |
| Approvals happen in OP.see; n8n only notifies | n8n cannot prove who approved |
| OP.see polls GitHub as well as receiving webhooks | A sleeping laptop misses webhooks |

## 2. What was tested

| Check | Result |
|---|---|
| Reference schema loaded into PostgreSQL 16 | 28 tables, no errors |
| Operations that must be refused, such as deploying without an approval or editing the audit trail | 16 of 16 refused |
| Valid operations in the same flow | 7 of 7 accepted |
| Tampering with an audit row as database owner | Detected at the correct row |
| Job queue commits and rolls back with release data | Confirmed with Procrastinate 3.12.0 |
| Cross-document consistency | See section 3 |

These ran in a temporary cloud workspace, not on your laptop.

## 3. Consistency check

A script ran 36 checks and all passed after corrections. It confirmed that:

- both state diagrams match the transition tables in the SQL exactly
- all 40 functional requirements are assigned to the same phase in the requirements and the plan
- every acceptance criterion belongs to a phase
- every ADR, threat, requirement and document reference exists
- all 8 diagrams render, and all JSON and YAML examples parse
- no credentials appear in the documents

Writing and checking the documents also exposed five design errors, all corrected:

1. A deployment could be inserted as already `queued`, skipping the approval check.
2. An approval could be marked approved without a recorded decision.
3. A release restored by rollback had no legal way back to `released`.
4. Revocable sessions were promised, but there was no table for them.
5. GitOps `push` events were expected from a GitHub App that is not installed on that repository.

## 4. What was not verified

| Item | Why | When |
|---|---|---|
| Windows edition, WSL, Docker and free disk space | Phase 0 could not read them | Before Phase 1: run the check in section 4.4 of the infrastructure document |
| Real memory use | The figures are planned limits | Each phase; the key test is 5.1 |
| Argo CD on k3d on this laptop | Not installed | Start of Phase 5 |
| Signature checking in n8n Community | Needs a running n8n | Task 4.2 |
| Whether Render, Supabase and Cloudflare ask for a card at sign-up | Not stated in the pages checked | Only if the fallback is used |

**Existing projects.** Only top-level folder names in your `Projects`, `Projects` subfolders, others and `Documents` folders were visible. None is named OP.see or ReleasePilot. Your `Projects` folder contains a `.git` folder, so it appears to be a Git repository itself. OP.see should live outside it, in `~/code/opsee` inside WSL, to avoid one repository inside another.

## 5. Questions for your review

**1. Can all five repositories be public?**
Recommended: yes. Free attestations, unlimited standard CI and deployment protection rules all need public repositories. If no, the evidence design in ADR-004 must change.

**2. How should approvals work while you are the only person?**
Recommended: ask a friend or classmate to act as release manager for the final demonstration, and allow recorded self-approval until then. The alternative is self-approval throughout, which is simpler but makes the separation-of-duties claim weaker.

**3. Should a rollback be allowed to an older version that now has a known critical vulnerability?**
This is a real trade-off. Allowing it restores service quickly but knowingly runs a vulnerable version. Blocking it keeps the rule absolute but may leave production broken. Recommended, and currently specified: allow it. Phase 5 would add a critical incident so that the risk is visible.

**4. Do you accept replacing Redis and Celery with PostgreSQL and Procrastinate?**
Recommended: yes. If you want Celery for your CV, it can be added behind the same interface, at the cost of an extra service and an outbox.

## 6. Next step

After you answer the questions and accept Phase 0, Phase 1 begins with the laptop check and then the `payments` and `orders` services. Creating GitHub repositories will need your separate approval.
