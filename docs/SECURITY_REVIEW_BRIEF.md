# Security review: brief for an independent reviewer

**Goal:** find a way to get a version into `prod-sim` that the policy should have refused, or to hide that it happened. Everything else is secondary.

**Time:** about half a day. **Needs:** Python 3.12, PostgreSQL 16 and Node; no account, key or cluster. `make check` runs the tests. Write findings into [SECURITY_REVIEW.md](SECURITY_REVIEW.md); report anything exploitable through [SECURITY.md](../SECURITY.md) first.

**Read first (10 minutes):** the diagrams in the [README](../README.md), then the [threat model](SECURITY_AND_THREAT_MODEL.md), sections 1 to 4 and 12.

## 1. Who may do what

`src/opsee/access.py` (`identify`, `refuse`, `GitHubSignIn`, `finish_sign_in`, `issue_token`) · `src/opsee/api.py` (the routes and their checks) · tests: `tests/test_access.py`

- Is there a route that changes something and misses a role, CSRF or recent-sign-in check? Compare each `access_rule` text, which is only documentation, with the code under it.
- Can a machine token, such as n8n's, reach a decision? Can a user of one team see or change another team's service?
- Are OAuth state, PKCE and the browser cookie bound to each other? Can `return_to` lead to another site?
- Can an administrator give themselves a role and approve? It is allowed, but is it always visible in the audit trail?

## 2. Deploying and going back

`src/opsee/deploy.py` (`decide`, `evaluate_deployment`, `_judge_again`, `apply_gitops`, `watch`, `start_rollback`) · `src/opsee/incidents.py` (`decide_recovery`, `reconcile_gitops`) · `src/opsee/adapters/github.py` (`GitHubApp.token`, `GitHubGitOps.write_digest`) · tests: `tests/test_release_flow.py`, `tests/test_intake_and_recovery.py`, `verification/e2e`

- Can anything change between the approval and the commit: digest, evidence, policy, scan? `_judge_again` compares a fingerprint. What is missing from it?
- Two requests, two workers, or a crash at any line: can one approval lead to two deployments, or none that is recorded?
- Can a rollback reach a version with a known critical finding, by automation or by a person?
- `watch` calls an unknown state "not healthy". Is there a path where "could not ask" ends as success?
- Could text from Git or GitHub, such as a commit message, make `find_commit` adopt a commit that OP.see did not write?

## 3. Builds and signatures

`repos/opsee-workflows/.github/workflows/release-build.yml` · `src/opsee/adapters/evidence.py` (`identity_problems`, `facts_from`, `GhAttestations`) · `src/opsee/domain/policy.py` (`evaluate`) · tests: `tests/test_adapters.py`, `tests/test_policy.py`

- Which certificate field is not checked and should be? Nine are, in `identity_problems`.
- Can code of a demo service influence the test report, scan result or digest that the trusted workflow signs? Look at what crosses from one job to the next.
- Can an outsider call the public workflow and get evidence that OP.see accepts?
- `_fetch` decides by the text of an error whether evidence is *missing* or *could not be checked*. Can that be abused?
- Does any missing, strange or additional value make a rule pass?

## 4. Database and audit trail

`src/opsee/migrations/0001_reference_schema.sql` (from `audit_events` to the end, and every `enforce_…` function) · `0002_operations.sql` · `src/opsee/db.py` · tests: `tests/test_release_flow.py`, `tests/test_operations.py`

- With only the role `opsee_app`, can you change or remove an audit event, or put one between two others, so that `audit_verify()` stays empty?
- Can you reach `approved` or `succeeded` with plain SQL as `opsee_app`, around the triggers?
- Each GitOps commit names the newest audit hash. Which changes are still invisible after a full restore of an edited database?
- Is any SQL built from text that a user controls?

## Known, so no finding

Plain HTTP on `127.0.0.1` · self-approval in the marked demonstration mode · the owner of the computer can change everything · rate limits live in one process · the scanner inside OP.see does not see Alpine's Python interpreter ([ADR-024](TECHNOLOGY_DECISIONS.md)) · no deployment with the real accounts yet.
