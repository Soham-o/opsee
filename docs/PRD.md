# OP.see: Product Requirements

Status: Phase 0, revised after owner review. Date: 2026-12-30.
Naming: the product is **OP.see**. "ReleasePilot" in the original brief is treated as an earlier name for the same product. Code, images and repositories use the slug `opsee`.

## 1. Business problem

Engineering teams release software through several disconnected tools: source control, CI, scanners, registries, deployment tools and monitoring. Each tool knows its own part. None of them can answer the question a release manager asks: *is this exact build safe to put in production, who agreed to it, and what do we do if it fails?*

| Problem | Consequence | OP.see's answer |
|---|---|---|
| No single view of releases | Status is gathered by asking people | One release record from commit to production |
| Checks and approvals vary by team | Unsafe releases pass; safe ones wait | Versioned policy, evaluated by code |
| Failures are investigated by hand | Slow recovery | Failure explanation with the failed job, step and evidence |
| History is scattered | Audits are guesswork | Append-only audit trail |
| Rollback is manual | Long outages, mistakes under pressure | Rollback target chosen before deployment, run automatically |

OP.see **coordinates** GitHub, GitHub Actions, GHCR, Argo CD, Kubernetes, Prometheus and n8n. It does not replace them.

## 2. Project goal

OP.see is also a portfolio project. It must show the ability to design, automate, operate and maintain a delivery system. That has two consequences: every integration must be real, and anything simulated must be labelled as simulated.

## 3. Users

| User | Needs | OP.see role |
|---|---|---|
| Developer | Know why a build or release is stuck | `developer` |
| Release manager | Decide on production with the facts in front of them | `release_manager` |
| Security approver | Accept or refuse known vulnerability risk | `security_approver` |
| Platform engineer | Register services, manage policy, operate OP.see | platform administrator |
| Auditor or reviewer | Reconstruct what happened, without write access | `viewer` |

`viewer`, `developer`, `release_manager` and `security_approver` are **team-level** roles: they apply only to that team's services. **Platform administrator** is a separate platform-level role. It manages configuration and grants no team role, so an administrator cannot approve or deploy unless a team has also given them that role.

## 4. Scope

**In scope for v1:** GitHub repositories, GitHub Actions, container images on GHCR, one Kubernetes cluster with three environments (`dev`, `staging`, `prod-sim`), Argo CD, n8n notifications, single organisation.

**Out of scope for v1**

- Other Git hosts, CI systems or registries
- Multi-tenant SaaS and billing
- Canary or blue-green traffic shifting (rolling updates only)
- Database migration rollback for managed applications; they must use backward-compatible migrations
- Real production infrastructure. `prod-sim` is a production *simulation* and is always labelled that way
- Policy waivers and emergency risk exceptions. A `block` rule has no override in v1, for deployments or rollbacks. A future version may consider exceptions. Documented, expiring waivers for unfixed findings that need approval (high and unknown) are separate and are designed in Phase 2

## 5. Use cases

| ID | Use case | Main flow |
|---|---|---|
| UC-1 | Register a service | Administrator links a repository, team, image, environments and policy |
| UC-2 | Release a healthy build | Merge to `main` → CI → evidence verified → `dev` → `staging` → approval → `prod-sim` → verified |
| UC-3 | Block an unsafe build | A critical vulnerability is found; the release is `blocked` with the finding listed |
| UC-4 | Accept a known risk | A high vulnerability needs a security approver as well as the release manager |
| UC-5 | Recover from a bad deployment | Verification fails → promotion stops → automatic rollback → incident opened |
| UC-6 | Explain a failed pipeline | A developer opens the run and sees the failed job, step and likely cause |
| UC-7 | Audit a release | A reviewer opens one release and sees the full timeline |
| UC-8 | Detect a change made outside OP.see | Someone edits the GitOps repository directly; OP.see opens an incident |
| UC-9 | Recover when rollback is unsafe | Verification fails and the rollback target now has a critical vulnerability → rollback blocked → critical incident with the reason → a release manager records a recovery decision |

## 6. Functional requirements

Priority: **M** must have for v1, **S** should have, **C** could have. "Phase" is where it is delivered.

### Module 1: Service registry

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| FR-1.1 | Register services with repository, team, runtime, image repository, trusted workflow and release branch | M | 3 |
| FR-1.2 | Configure each service's environments, GitOps path, health URL and policy version | M | 3 |
| FR-1.3 | Record dependencies between services and show them on the release page | S | 3 |
| FR-1.4 | Keep platform administration separate from team-level roles | M | 3 |

### Module 2: Pipeline intelligence

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| FR-2.1 | Receive GitHub webhooks, verify signatures and ignore duplicates | M | 3 |
| FR-2.2 | Reconcile with the GitHub API on a schedule so missed webhooks do not lose releases | M | 3 |
| FR-2.3 | Record runs, jobs, results, duration and pull request links | M | 3 |
| FR-2.4 | Explain a failure using rules: failed job, failed step, failed test names, category | M | 3 |
| FR-2.5 | Create a release only for a successful run of the trusted workflow on the release branch | M | 3 |

### Module 3: Security and artifact validation

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| FR-3.1 | CI builds one image, pushes it and identifies it by digest | M | 1 |
| FR-3.2 | CI produces a CycloneDX SBOM and signed attestations for provenance, SBOM and test results | M | 2 |
| FR-3.3 | OP.see accepts an attestation only if the signature, signer workflow, reviewed workflow commit, registered source repository, release branch, source commit and image digest all match | M | 3 |
| FR-3.4 | OP.see runs its own Trivy scan of the digest; CI scan results are feedback, not evidence | M | 3 |
| FR-3.5 | Secret and infrastructure-configuration scans run in CI and are attested | M | 2 |
| FR-3.6 | Store normalised results and the full report for each artifact | M | 3 |
| FR-3.7 | Rescan every running version and every possible rollback target daily | M | 5 |

### Module 4: Policy engine

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| FR-4.1 | Evaluate versioned YAML policy with a pure, deterministic Python function | M | 3 |
| FR-4.2 | Return `allow`, `require_approval` or `deny`, with a reason for every rule | M | 3 |
| FR-4.3 | Deny when evidence is missing, invalid or too old | M | 3 |
| FR-4.4 | Evaluate again before every environment | M | 3 |
| FR-4.5 | Store the inputs so any verdict can be replayed | M | 3 |
| FR-4.6 | Evaluate every rollback, automatic or requested. Deny it if the target has a known critical vulnerability or no current scan | M | 3 |

### Module 5: Approvals and workflow

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| FR-5.1 | Request approval with the digest, policy result, changes and rollback target shown | M | 3 |
| FR-5.2 | Accept decisions only from a signed-in user with the required role, with a reason | M | 3 |
| FR-5.3 | Expire approvals, and invalidate them when the policy result changes | M | 3 |
| FR-5.4 | Refuse self-approval by default. Allow it only under an explicit demonstration configuration, and label it as self-approval everywhere it appears | M | 3 |
| FR-5.5 | n8n sends approval, failure, completion, incident and reminder messages | M | 4 |
| FR-5.6 | n8n has no permission to approve, deploy or change a release | M | 4 |

### Module 6: Deployment

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| FR-6.1 | Deploy by committing a digest to the GitOps repository; Argo CD applies it | M | 5 |
| FR-6.2 | Promote in order: `dev`, `staging`, `prod-sim` | M | 5 |
| FR-6.3 | Allow one active deployment per service and environment | M | 3 |
| FR-6.4 | Roll back only to an earlier successful deployment of the same service and environment that passes the rollback gate, recorded as a deployment | M | 5 |
| FR-6.5 | Detect GitOps changes that OP.see did not make | M | 5 |

### Module 7: Observability and recovery

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| FR-7.1 | Verify a deployment: Argo CD healthy, running digest matches, health URL passes for a set period | M | 5 |
| FR-7.2 | Add error-rate and latency checks from Prometheus to verification | M | 6 |
| FR-7.3 | Halt promotion when verification fails, then roll back if the target passes the rollback gate | M | 5 |
| FR-7.4 | Open an incident for each failure and record recovery time | M | 6 |
| FR-7.5 | Expose metrics, structured logs and traces that share a correlation ID | M | 6 |
| FR-7.6 | When no safe rollback exists, open a critical incident that states why, and keep it open until a release manager records a recovery decision | M | 5 |

### Module 8: Audit and reporting

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| FR-8.1 | Write an append-only audit event in the same transaction as every important change | M | 3 |
| FR-8.2 | Detect tampering with the audit trail | M | 3 |
| FR-8.3 | Show and export the full timeline of one release | M | 3 |
| FR-8.4 | Report deployment frequency, lead time, change failure rate and recovery time | S | 6 |

### Optional AI assistance

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| FR-9.1 | Summarise logs or risk as clearly labelled advice, off by default. The policy engine cannot read it | C | 8 |

## 7. Non-functional requirements

Targets are design goals. The phase that delivers each item must measure it.

| ID | Area | Requirement |
|---|---|---|
| NFR-1 | Reliability | Any job can run twice without a second commit, deployment, approval or message being created by OP.see |
| NFR-2 | Reliability | After the API, worker or database is killed mid-release, the release resumes or fails visibly within 10 minutes of recovery |
| NFR-3 | Reliability | A missed webhook is recovered by reconciliation within 5 minutes while OP.see is running |
| NFR-4 | Performance | Webhook acknowledged in under 1 second at the 95th percentile |
| NFR-5 | Performance | Read endpoints respond in under 300 ms at the 95th percentile with 1,000 releases stored |
| NFR-6 | Security | No long-lived cloud or registry credentials in CI; no secrets in Git, images or logs |
| NFR-7 | Security | Production changes need an authenticated decision, enforced by code and by the database. Automatic rollback is covered by the approval that named its target |
| NFR-8 | Footprint | Core profile runs within 2 GB; the full demo within an 8 GB WSL limit |
| NFR-9 | Reproducibility | A new developer goes from clone to running core stack in under 30 minutes using documented commands |
| NFR-10 | Cost | No paid service and no payment card is needed for the primary setup |
| NFR-11 | Quality | Policy engine and state machine have 100% branch coverage; the rest at least 80% |

## 8. Acceptance criteria for v1

Each one is an automated or scripted scenario in Phase 8.

| ID | Scenario | Expected result | Covers |
|---|---|---|---|
| AC-1 | Merge a healthy change to `orders` | Reaches `prod-sim` after one approval; the running digest equals the approved digest | UC-2 |
| AC-2 | Build an image with a known critical vulnerability | Release is `blocked`; no deployment is created | UC-3 |
| AC-3 | Build an image with a fixable high vulnerability | Two approvals are needed; either rejection stops it | UC-4 |
| AC-4 | Send the same webhook 10 times at once | One delivery row, one release | NFR-1 |
| AC-5 | Stop OP.see, merge a change, start OP.see | The release appears without a webhook | NFR-3 |
| AC-6 | Deploy a version that starts but returns errors, with a clean rollback target | Promotion stops, the previous digest is restored, an incident records recovery time | UC-5 |
| AC-7 | Approve with an n8n token | `403`, and an audit event is written | FR-5.6 |
| AC-8 | Present images attested by (a) the application's own workflow, (b) the trusted workflow called from an unregistered repository, (c) an unreviewed commit of the trusted workflow, and (d) for a different digest | Evidence is `invalid` in all four cases; no release becomes `eligible` | FR-3.3 |
| AC-9 | Kill the worker during the GitOps commit | After restart there is exactly one commit | NFR-2 |
| AC-10 | Edit the GitOps repository by hand | `unmanaged_change` incident is opened | UC-8 |
| AC-11 | Change one audit row as database owner | Verification reports the exact row | FR-8.2 |
| AC-12 | A new vulnerability appears after approval | The approval is invalidated and the deployment does not start | FR-5.3 |
| AC-13 | Verification fails and the approved rollback target now has a critical vulnerability | No rollback commit is made; a critical `rollback_blocked` incident gives the reason; it cannot be closed until a release manager records a recovery decision | UC-9 |
| AC-14 | The author approves their own release, first under the standard policy, then under the demonstration policy | Refused with `403`; then accepted, and shown as self-approval on the release page, in the audit trail and in the export | FR-5.4 |

## 9. Risks

| Risk | Effect | Response |
|---|---|---|
| 16 GB RAM is not enough for everything at once | Slow or unstable demo | Profiles, memory limits, and a measurement gate at each phase |
| One person plays every role | Approval looks artificial | Self-approval off by default, demonstration configuration only, always labelled; a second GitHub user for the final demonstration if available (ADR-010) |
| Free services change terms | Hosting plan breaks | The primary setup depends only on GitHub; everything else is local |
| Scope is large for one person | Project stalls | Each phase ends in something that can be shown on its own |
| Supply-chain attack on CI tools | Credentials leak | Pinning by SHA and digest, minimal permissions (see threat T-3) |
