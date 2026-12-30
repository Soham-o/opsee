# OP.see: System Architecture

Status: Phase 0, revised after owner review. Decisions are recorded in [TECHNOLOGY_DECISIONS.md](TECHNOLOGY_DECISIONS.md) as ADR-001 to ADR-015.

## 1. Principles

1. **PostgreSQL holds the truth about releases. Git holds the truth about what should be running.** Nothing else is authoritative.
2. **Evidence is verified, not reported.** A green status from another system starts work; it never finishes a decision.
3. **Missing information means no.** Every gate fails closed.
4. **Every step can be repeated.** Crashes and duplicates are normal.
5. **Only one component decides.** The Python policy engine and state machine decide. n8n informs people, Argo CD applies Git, and AI (if used) advises.

## 2. Review of the proposed architecture

| Finding | Type | Resolution |
|---|---|---|
| The CI pipeline reports on itself | Trust gap | Trusted reusable workflow, attestations and an independent scan (ADR-004) |
| A linear flow from GitHub webhook onwards | Missed events | Reconciliation loop (ADR-006) |
| PostgreSQL and Redis both hold workflow progress | Consistency | One store (ADR-003) |
| n8n sits between policy and deployment | Trust gap, single point of failure | n8n moved to the side; a stopped n8n delays messages only (ADR-005) |
| Nothing checks that the approved image is the one running | Missing component | Running-digest check after deployment |
| Nothing notices direct edits to the GitOps repository | Missing component | Drift detector |
| No sign-in or role model | Missing component | GitHub sign-in, roles per team |
| No plan for how GitHub reaches a laptop | Missing component | Optional tunnel plus reconciliation |
| Metrics planned, but no home for logs and traces | Missing component | Structured logs now; storage decided in Phase 6 |
| OP.see inside the cluster it deploys to | Failure coupling | OP.see runs outside the cluster (ADR-009) |

## 3. High-level architecture

```mermaid
flowchart TB
    dev([Developer]) -->|merge| app[App repositories]
    subgraph GH[GitHub]
        app -->|calls| wf[opsee-workflows<br/>trusted build]
        wf -->|image by digest| ghcr[(GHCR)]
        wf -->|signed attestations| att[(Attestations)]
        gitops[(opsee-gitops)]
    end
    subgraph CP[OP.see control plane: Docker Compose]
        api[API]
        worker[Worker]
        pg[(PostgreSQL<br/>state, evidence, audit, jobs)]
        ui[Dashboard]
        ui --> api
        api --> pg
        worker --> pg
    end
    subgraph K8S[k3d cluster]
        argo[Argo CD]
        envs[dev / staging / prod-sim]
        argo --> envs
    end
    app -.->|webhook, optional| api
    worker -->|poll runs, verify| app
    worker -->|verify| att
    worker -->|scan digest| ghcr
    worker -->|commit digest| gitops
    argo -->|pull| gitops
    envs -->|pull image| ghcr
    worker -->|read status| argo
    worker -->|health and metrics| envs
    worker -->|signed event| n8n[n8n]
    n8n --> people([Release manager])
    people -->|sign in and decide| ui
    prom[Prometheus and Grafana] --- worker
```

## 4. Components

| Component | Responsibility | Must not |
|---|---|---|
| **API** | Authentication, validation, webhook intake, reads, decisions | Call external systems during a request, except GitHub during sign-in |
| **Worker** | Evidence, evaluation, GitOps commits, verification, notifications, reconciliation | Accept input from outside |
| **Policy engine** | Pure function: policy + facts + time → verdict | Do any I/O, read the clock or read AI output |
| **State machine** | The only code that changes release or deployment status | Be bypassed; the database also enforces it |
| **PostgreSQL** | Durable state, audit and job queue | Be exposed outside the Compose network |
| **Dashboard** | Shows releases; collects decisions | Contain any authorisation logic of its own |
| **n8n** | Formats and routes messages, reminders, escalation | Approve, deploy or hold release state |
| **Trusted workflow** | Test, build, push, SBOM, attest | Accept commands from callers, or be trusted at a commit that was not reviewed |
| **GitOps repository** | Desired state for each environment | Be edited by people for image versions |
| **Argo CD** | Makes the cluster match Git; reports health | Be told what to deploy by any other route |
| **Prometheus, Grafana** | Metrics for verification and dashboards | Block releases by themselves; the engine reads them |

### Worker job types

| Job | Trigger | Safe to repeat because |
|---|---|---|
| `ingest_run` | Webhook or reconciler | Upsert on run ID and attempt |
| `collect_evidence` | Release created, or evidence too old | Adds a new row; the newest is used |
| `evaluate_policy` | Evidence ready, or before a deployment | Pure function; new row each time |
| `apply_gitops` | Deployment queued | Checks the file and commit trailer first |
| `watch_sync` | Commit made | Read only |
| `verify_deployment` | Argo CD healthy | Read only until the final transition |
| `start_rollback` | Verification or sync failed | The one-active-deployment index. Evaluates the rollback gate before any commit |
| `deliver_notification` | Any notable event | `dedupe_key`; n8n also checks the event ID |
| `rescan_live_artifacts` | Daily, for running versions and rollback targets | Adds a new row; the newest is used |
| `reconcile_github` | Every 2 minutes | Same path as `ingest_run` |
| `reconcile_deployments` | Every 2 minutes | Compares and reports; finds stuck deployments and drift |
| `expire_approvals` | Every minute | Conditional update |

## 5. Data flow

### 5.1 Build and evidence

```mermaid
sequenceDiagram
    participant D as Developer
    participant A as App repo
    participant W as Trusted workflow
    participant R as GHCR
    participant O as OP.see
    participant P as PostgreSQL
    D->>A: Merge to main
    A->>W: Call reusable workflow
    W->>W: Test, build, scan
    W->>R: Push image (digest)
    W->>R: Attest provenance, SBOM, tests, scans
    A-->>O: workflow_run webhook (may be lost)
    O->>P: Store delivery and job in one transaction
    O->>A: Fetch run and jobs from GitHub API
    O->>P: Create artifact and release
    O->>R: Verify attestations for the digest
    O->>R: Pull and scan the digest with Trivy
    O->>P: Store evidence and policy verdict
```

### 5.2 Production deployment and recovery

```mermaid
sequenceDiagram
    participant O as OP.see
    participant N as n8n
    participant H as Release manager
    participant G as opsee-gitops
    participant C as Argo CD and cluster
    O->>O: Re-check evidence age and policy
    O->>O: Create approval, choose rollback target
    O->>N: approval.requested (signed)
    N->>H: Message with link
    H->>O: Sign in, approve with reason
    O->>O: Check role, digest and expiry again
    O->>G: Commit digest with deployment ID
    C->>G: Pull and sync
    O->>C: Healthy? Running digest matches? Health URL? Metrics?
    alt All checks pass for the whole window
        O->>O: Deployment succeeded, release released
    else Any check fails
        O->>O: Deployment failed, release halted, incident opened
        O->>O: Scan the rollback target and evaluate the rollback gate
        alt Target passes
            O->>G: Commit previous digest (new deployment)
            C->>G: Pull and sync
            O->>C: Verify again
        else Target is unsafe or cannot be checked
            O->>O: Rollback rejected, critical rollback_blocked incident
            O->>N: incident.opened with the reason
            H->>O: Record a recovery decision
        end
    end
```

Approving production also approves returning to the named rollback target if verification fails, **provided the target is still safe at that moment**. The approval page says so. That makes automatic rollback an authorised production change. OP.see never swaps in a different target by itself.

## 6. Policy engine

```yaml
apiVersion: opsee/v1
name: standard
release_policy:
  tests_required: true
  provenance_required: true
  sbom_required: true
  secrets_found: block
  critical_vulnerabilities: block
  high_vulnerabilities: approval_required
  unknown_vulnerabilities: approval_required
  config_scan_high: approval_required
  max_scan_age_hours: 24
  rollback_critical_vulnerabilities: block
  staging_health_check: required
  production_approval: required
  allow_self_approval: false
  approval_ttl_hours: 24
```

This extends the example in the brief. `secrets_found`, `high_vulnerabilities` and `config_scan_high` take `block`, `approval_required` or `allow`. In v1, `critical_vulnerabilities` and `rollback_critical_vulnerabilities` accept only `block`, and `production_approval` accepts only `required`; any other value is rejected when the policy is published. The keys are written out so that the rule is visible in every policy. `unknown_vulnerabilities` covers findings that nobody has rated yet. It accepts `block` or `approval_required`, never `allow`, because an unrated finding may turn out to be critical (owner's decision, 2026-12-30). Unknown keys are also rejected, so a typing mistake cannot silently disable a rule.

**Demonstration policy.** Self-approval needs all three of these: a policy marked `demonstration: true`, `allow_self_approval: true` inside it, and the server started with `OPSEE_DEMO_MODE=true`. A policy with only the second is rejected.

```yaml
apiVersion: opsee/v1
name: demonstration
demonstration: true
release_policy:
  tests_required: true
  provenance_required: true
  sbom_required: true
  secrets_found: block
  critical_vulnerabilities: block
  high_vulnerabilities: approval_required
  unknown_vulnerabilities: approval_required
  config_scan_high: approval_required
  max_scan_age_hours: 24
  rollback_critical_vulnerabilities: block
  staging_health_check: required
  production_approval: required
  allow_self_approval: true
  approval_ttl_hours: 24
```

Demonstration mode relaxes only who may approve. Every security rule stays the same.

**Outcome.** The strictest rule result wins: `deny`, then `require_approval`, then `allow`. An error inside a rule counts as `deny`.

| Gate | Rules evaluated | When |
|---|---|---|
| Eligibility | Provenance, tests, SBOM, secrets, vulnerabilities, configuration | Evidence collected |
| `dev` | Same, with the current scan age | Before each `dev` deployment |
| `staging` | Same, plus `dev` succeeded | Before each `staging` deployment |
| `prod-sim` | Same, plus `staging` verified **for the same digest**, plus approvals | Before approval, and again before the commit |
| Rollback | Target succeeded earlier for the same service and environment; its scan is within `max_scan_age_hours`; no critical vulnerabilities | When a target is chosen, and again immediately before a rollback, in every environment |

Approvals are required for `prod-sim`. For `dev` and `staging`, a rule set to `approval_required` is recorded as a warning, so finding a high vulnerability does not stop testing the fix. A `block` rule blocks everywhere.

**Rollback gate.** A high vulnerability in the target is recorded as a warning, because that version was accepted before. If the scan is too old, OP.see scans again; if it cannot, the target counts as unsafe. The daily rescan keeps this from happening during an outage in normal use.

**When no safe rollback exists,** OP.see leaves the cluster as it is, opens a critical incident with one of these reasons, and waits:

| Reason | Meaning |
|---|---|
| `critical_vulnerability` | The approved target now has a known critical vulnerability; the incident lists it |
| `scan_unavailable` | The target could not be scanned recently enough |
| `no_known_good` | There is no earlier successful version, for example on a first deployment |

A release manager then records `fix_forward`, `older_safe_version` or `hold`. An older version must pass the same gate.

## 7. Communication

| From → to | Protocol | Authentication | Timeout and retry |
|---|---|---|---|
| GitHub → API | HTTPS webhook | HMAC-SHA256 signature | Answer in under 1 s; recovered by reconciliation |
| Browser → API | HTTPS or localhost, JSON | Session cookie, CSRF token | None |
| Worker → GitHub | HTTPS REST | App installation token (1 hour) | 10 s; 5 tries, exponential with jitter; obeys rate-limit headers |
| Worker → GHCR | HTTPS OCI | Anonymous for public images | 5 min for a scan; 3 tries |
| Worker → Argo CD | HTTPS REST on the Docker network | Read-only account token | 10 s; polled until the deadline |
| Worker → n8n | HTTP on the Docker network | HMAC signature and timestamp | 5 s; 8 tries over about 1 hour |
| n8n → API | HTTP on the Docker network | Scoped token | n8n retry settings |
| Argo CD → GitOps | HTTPS Git | None (public, read-only) | Argo CD default polling |
| Cluster → Prometheus | OTLP through the Collector | Docker network only | Collector queue |

## 8. Trust boundaries

```mermaid
flowchart LR
    subgraph U[Untrusted]
        net([Internet])
        pr([Pull requests])
    end
    subgraph S[Semi-trusted]
        repo[App repo code and workflow]
        n8n[n8n]
        ns[Workloads]
    end
    subgraph T[Trusted]
        twf[opsee-workflows]
        cp[OP.see API and worker]
        db[(PostgreSQL)]
        go[(opsee-gitops)]
    end
    net -->|B1: signature, sign-in| cp
    pr -->|B2: no secrets, read-only token| repo
    repo -->|B3: registered repo, reviewed commit| twf
    n8n -->|B4: read and receipt only| cp
    cp -->|B5: write one repository| go
    cp --> db
    go -->|B6: digest and registry rules| ns
```

Controls for each boundary are in [SECURITY_AND_THREAT_MODEL.md](SECURITY_AND_THREAT_MODEL.md).

## 9. Failure handling

| Failure | Detection | Behaviour | Ends as |
|---|---|---|---|
| Duplicate webhook | Primary key conflict | `202`, no new work | No change |
| Lost webhook or sleeping laptop | Reconciler | Run is picked up on the next pass | Normal flow |
| GitHub API down or rate limited | Error or header | Retry with backoff, then stop | `evidence_failed`, can be retried |
| Attestation missing or wrong signer | Verification result | No retry; this is a verdict | `blocked` |
| Trivy or its database unavailable | Exit code | Retry; an old scan is used only within `max_scan_age_hours` | `evidence_failed` or `blocked` |
| Worker crashes mid-job | Stalled-job check | Job runs again | Continues |
| Crash after the Git commit, before it is recorded | Deployment ID in the commit trailer | The existing commit is adopted | Continues, one commit |
| Two commits race in GitOps | GitHub returns a conflict | Fetch the file again, re-check, retry | Continues |
| Argo CD does not sync in time | 10-minute deadline | Same as a failed health check | `failed` + `halted` |
| Health check fails | `verify_deployment` | Stop promotion, open incident, roll back if the target passes the rollback gate | `failed` + `halted` |
| **Rollback target is unsafe** | Rollback gate | No commit. Critical `rollback_blocked` incident with the reason | Needs a recovery decision |
| **Rollback also fails** | Same checks | Critical incident. **No further automatic action** | Needs a person |
| First ever deployment fails | No known-good target | Critical `rollback_blocked` incident, reason `no_known_good` | Needs a recovery decision |
| n8n down | Delivery errors | Retry; the approval is visible in the dashboard | Message delayed |
| PostgreSQL down | Connection error | API returns `503`; worker waits | Resumes |
| Laptop off during verification | Deadline passed on restart | Verification starts again from the beginning | Correct result, later |

Retries have limits. When they run out the state is visible and needs a person; nothing loops forever.

## 10. Single points of failure

| Component | Accepted? | Reason |
|---|---|---|
| Laptop | Yes | Demonstration system. Workloads and state recover on restart |
| PostgreSQL | Yes | Daily dump and tested restore |
| GitHub | Yes | Source, CI, registry and sign-in all depend on it. No free alternative improves this |
| n8n | Avoided | Not in the decision path |
| Argo CD | Reduced | Running applications continue; only new deployments wait |

## 11. Observability

- **Correlation ID.** Created with the release, stored on audit events, and included in logs, traces, commit trailers and notifications.
- **Logs.** JSON to standard output, with a redaction filter for tokens, cookies and authorisation headers.
- **Metrics.** Examples: `opsee_releases_total{status}`, `opsee_deployment_duration_seconds{environment,kind}`, `opsee_policy_outcomes_total{outcome}`, `opsee_job_failures_total{job}`, `opsee_webhook_deliveries_total{outcome}`, `opsee_reconciler_lag_seconds`.
- **Health.** `/healthz` reports that the process is alive. `/readyz` checks the database and migrations.

## 12. Repositories

| Repository | Contents | Who can write |
|---|---|---|
| `opsee` | API, worker, dashboard, Compose files, n8n exports, docs | Maintainer through pull request |
| `opsee-workflows` | Trusted reusable workflow | Maintainer through pull request; tightest rules |
| `opsee-gitops` | Helm chart, values per environment, Argo CD apps | `opsee-deployer` for image digests; pull request for the rest |
| `opsee-demo-orders` | Orders demo service | Developer |
| `opsee-demo-payments` | Payments demo service; Orders calls it | Developer |

They are separate because the permissions differ. In particular, application developers must not be able to change `opsee-workflows` or `opsee-gitops`.
