# OP.see: Phased Implementation Plan

Status: Phase 0, for review. Progress is tracked in [PROGRESS.md](PROGRESS.md).

## 1. How phases work

- A phase starts only after the previous one is reviewed and accepted.
- Every phase ends with something that can be demonstrated on its own.
- **Common definition of done:** tests pass in CI; documents are updated; no secrets are in Git; memory use is measured and recorded; limitations are written down; the demonstration was run from a clean checkout.
- Effort is a relative size (S, M, L), not a date.

```mermaid
flowchart LR
    P0[0 Architecture] --> P1[1 Apps and CI]
    P1 --> P2[2 Security evidence]
    P2 --> P3[3 Control plane]
    P3 --> P4[4 n8n]
    P3 --> P5[5 GitOps]
    P5 --> P6[6 Observability]
    P5 --> P7[7 OpenTofu]
    P4 --> P8[8 Validation]
    P6 --> P8
    P7 --> P8
```

Phases 4 and 5 depend only on Phase 3. The default is numeric order, but they can be swapped.

## 2. Phase 1: Demo applications and CI (M)

**Goal:** two real services whose images are built, tested and published by digest.

| Task | Detail |
|---|---|
| 1.1 | Confirm laptop readiness with the check in the infrastructure document |
| 1.2 | Create the five public repositories (needs approval) |
| 1.3 | Build `payments`: create and read payments, `/healthz`, `/readyz`, `/version`, `/metrics` |
| 1.4 | Build `orders`: creates an order and calls `payments`, with a timeout and clear failure |
| 1.5 | Add a fault switch (`FAULT_MODE=errors\|slow\|unhealthy`) for later recovery tests. It is off by default and labelled as test equipment |
| 1.6 | Write multi-stage Dockerfiles: non-root user, read-only file system, pinned base image digest |
| 1.7 | Build the reusable workflow in `opsee-workflows`: lint, test, build, push by digest |
| 1.8 | Lint workflows with `actionlint` and `zizmor`; protect branches |

**Tests:** unit tests, API tests, a contract test between the services, and a container start test.
**Done when:** a merge publishes an image with a known digest; a pull request runs tests but cannot publish; a failing test prevents the image. **Covers:** FR-3.1.

## 3. Phase 2: Security and artifact evidence (M)

**Goal:** each image carries evidence that someone else can verify.

| Task | Detail |
|---|---|
| 2.1 | Choose and pin a Trivy image digest after checking the advisory and the image signature |
| 2.2 | Add scans for vulnerabilities, secrets and configuration |
| 2.3 | Generate a CycloneDX SBOM |
| 2.4 | Attest provenance, SBOM, test results and scan results against the digest |
| 2.5 | Write a verification script that applies every check in section 6 of the security document |
| 2.6 | Keep a deliberately vulnerable image on a test branch for AC-2 and AC-3 |
| 2.7 | Measure report sizes and update the retention estimate |

**Tests:** verification succeeds for a good image and fails for a wrong signer, wrong repository, wrong digest and missing attestation.
**Done when:** verification works from a machine with no special access, and all four failure cases are rejected. **Covers:** FR-3.2, FR-3.5.

## 4. Phase 3: Release control plane (L)

**Goal:** OP.see turns a trusted build into a release and reaches a correct, explained verdict. No deployments yet.

| Step | Tasks |
|---|---|
| 3a Foundation | Project layout, configuration, Compose `core` profile, `make` commands, migrations from the reference schema, structured logs, health endpoints |
| 3b Domain | Policy engine and state machine as pure code, with tests written first |
| 3c Intake | Create `opsee-reader` App (needs approval); webhook endpoint; reconciler; pipeline records; failure explanation |
| 3d Evidence | Attestation verification, worker-side Trivy scan, evidence storage |
| 3e Access | GitHub sign-in, roles, sessions, tokens, approvals, audit verification |
| 3f Dashboard | Release list, release detail with timeline, approval page |

**Tests:** 100% branch coverage of the policy engine and state machine; property tests that no sequence of events reaches `queued` without the required approvals; concurrency tests; every endpoint against every role; worker killed at each step; the database tests from Phase 0 in CI.
**Done when:** AC-2, AC-4, AC-5, AC-8 and AC-11 pass; the approval parts of AC-3, AC-7 and AC-12 pass against a deployment held at `queued`. **Covers:** FR-1.x, FR-2.x, FR-3.3, FR-3.4, FR-3.6, FR-4.x, FR-5.1 to FR-5.4, FR-6.3, FR-8.1 to FR-8.3.

This is the largest phase. Each step from 3a to 3f is reviewed separately.

## 5. Phase 4: n8n automation (S)

**Goal:** the right people hear about the right events, and n8n holds no authority.

| Task | Detail |
|---|---|
| 4.1 | Add n8n to the `automation` profile, version pinned |
| 4.2 | Test signature verification in n8n Community before building workflows |
| 4.3 | Choose a message channel (needs a decision: Telegram, Discord, Slack or email) |
| 4.4 | Build six workflows: production approval, release notifications, failed pipeline, deployment report, incident escalation, approval reminders |
| 4.5 | Export workflows to Git without credentials; script the import |

**Tests:** bad signature rejected; duplicate event ignored; n8n stopped for 10 minutes and then recovered; every OP.see write endpoint returns `403` for the n8n token except receipts.
**Done when:** AC-7 passes and a clean n8n can be rebuilt from Git. Events that need real deployments are tested in Phase 5. **Covers:** FR-5.5, FR-5.6.

## 6. Phase 5: GitOps deployment (L)

**Goal:** an approved digest reaches the cluster only through Git, and a bad one is removed automatically.

| Task | Detail |
|---|---|
| 5.1 | **Entry test:** run k3d, Argo CD and demo applications; measure memory; decide k3d, kind or Codespaces |
| 5.2 | Helm chart and values for each environment |
| 5.3 | Argo CD projects and applications; namespaces, quotas, network policies, admission policy |
| 5.4 | Create `opsee-deployer` App (needs approval); GitOps writer with commit trailers |
| 5.5 | Sync watcher and verification: Argo CD health, running digest, health URL |
| 5.6 | Automatic and manual rollback |
| 5.7 | Drift detection |

**Tests:** crash between commit and record; competing commits; sync timeout; failed health check; failed rollback; first deployment with no rollback target; image by tag rejected.
**Done when:** AC-1, AC-3, AC-6, AC-9, AC-10 and AC-12 pass in the real cluster. **Covers:** FR-6.1, FR-6.2, FR-6.4, FR-6.5, FR-7.1, FR-7.3.

## 7. Phase 6: Observability and recovery (M)

**Goal:** see what is happening, and use live metrics to decide whether a deployment is healthy.

| Task | Detail |
|---|---|
| 6.1 | OpenTelemetry in the API, worker and demo applications |
| 6.2 | Prometheus, Grafana and Collectors, with dashboards stored as code |
| 6.3 | Error-rate and latency checks in verification. Too little traffic counts as "unknown", never as healthy |
| 6.4 | Incident records, recovery time and delivery metrics |
| 6.5 | Decide on log and trace storage from measured memory |

**Tests:** each fault mode is detected; a Prometheus outage does not pass a deployment; a fault produces a complete incident record.
**Done when:** one release can be followed by correlation ID through logs, metrics and audit. **Covers:** FR-7.2, FR-7.4, FR-7.5, FR-8.4.

## 8. Phase 7: Infrastructure as Code (M)

**Goal:** the setup can be rebuilt from code, and changes are reviewed before they apply.

| Task | Detail |
|---|---|
| 7.1 | Import the existing repositories, rulesets and environments into OpenTofu |
| 7.2 | Bootstrap the cluster and Argo CD |
| 7.3 | Encrypted state, backup and recovery steps |
| 7.4 | CI: format, validate, test, configuration scan |
| 7.5 | Gate: apply accepts only a saved plan whose hash was approved in the pull request |

**Tests:** plan shows no changes after import; an unapproved or changed plan is refused; the cluster can be destroyed and rebuilt.
**Done when:** a rebuilt cluster returns to the state in Git without manual steps.

## 9. Phase 8: Enterprise validation (M)

**Goal:** prove the claims, then publish.

| Task | Detail |
|---|---|
| 8.1 | Run AC-1 to AC-12 as an end-to-end suite |
| 8.2 | Failure simulation: stop each component during a release |
| 8.3 | Load test: webhook bursts, and reads with 1,000 releases |
| 8.4 | Security review against every threat; restore a backup |
| 8.5 | Setup test by someone who has not seen the project |
| 8.6 | Runbooks, demonstration video, portfolio page (publication needs approval) |
| 8.7 | Optional: AI summaries (FR-9.1) |

**Done when:** every acceptance criterion passes from a clean checkout and results are published with their real numbers, including any missed target.

## 10. Coverage

| Requirements | Phase |
|---|---|
| FR-3.1 | 1 |
| FR-3.2, FR-3.5 | 2 |
| FR-1.1–1.3, FR-2.1–2.5, FR-3.3, FR-3.4, FR-3.6, FR-4.1–4.5, FR-5.1–5.4, FR-6.3, FR-8.1–8.3 | 3 |
| FR-5.5, FR-5.6 | 4 |
| FR-6.1, FR-6.2, FR-6.4, FR-6.5, FR-7.1, FR-7.3 | 5 |
| FR-7.2, FR-7.4, FR-7.5, FR-8.4 | 6 |
| FR-9.1 | 8 |

## 11. Actions that need your approval

Creating repositories, GitHub Apps or accounts; publishing images; sending messages to a real channel; running the tunnel; applying OpenTofu; publishing the portfolio.
