# OP.see: Technology Decisions

Status: Phase 0, revised after owner review. Date: 2026-12-30.
Pricing and limits behind these decisions are in [INFRASTRUCTURE_AND_HOSTING.md](INFRASTRUCTURE_AND_HOSTING.md).

## 1. Changes from the proposed stack

| Proposed | Decision | Why |
|---|---|---|
| Redis | **Removed** | Its only job was to carry Celery's queue. The queue now lives in PostgreSQL (ADR-003) |
| Celery | **Replaced by Procrastinate** | A job can be saved in the same transaction as the release state |
| CI security results | **Kept as feedback, not trusted as evidence** | The team being checked can edit its own pipeline (ADR-004) |
| n8n approval workflow | **n8n notifies; the decision is made in OP.see** | n8n cannot prove who clicked a link (ADR-005) |
| `trivy-action` | **Pinned Trivy container image instead** | The action's tags were hijacked in March 2026 (ADR-008) |
| Webhooks as the trigger | **Webhooks plus reconciliation** | A laptop that sleeps will miss webhooks (ADR-006) |
| One GitHub App | **Two GitHub Apps** | One reads application repositories, one writes only to GitOps (ADR-007) |
| Three clusters | **One cluster, three namespaces** | 16 GB RAM (ADR-009) |

Everything else in the brief is kept.

## 2. Selected technologies

| Area | Choice | Purpose | Alternatives considered |
|---|---|---|---|
| Language | Python 3.12+ | API, worker and policy engine in one codebase | Go: better for operators, slower to build here |
| API | FastAPI, Pydantic | Typed requests and a generated OpenAPI document | Django: brings an admin we do not need |
| Data access | SQLAlchemy 2, Alembic | Explicit transactions, reviewed migrations | Raw SQL only; SQLModel |
| Database | PostgreSQL 16+ | State, evidence, audit, queue | SQLite: no row locks or `LISTEN/NOTIFY` |
| Jobs | Procrastinate 3 | Transactional jobs, retries, periodic tasks | Celery, Dramatiq, arq (all need a broker) |
| Dashboard | React, TypeScript, Tailwind CSS, Vite | Release view and approvals | Server-rendered templates: less code, weaker portfolio value |
| Automation | n8n Community, self-hosted | Notification routing people can edit | Python notifier: simpler, but loses the visual workflows |
| CI | GitHub Actions | Free for public repositories, provides OIDC identity | Self-hosted Jenkins: heavy for this laptop |
| Registry | GitHub Container Registry | Same identity as CI, digest addressing | Docker Hub |
| Signing | GitHub artifact attestations (Sigstore) | Proves which workflow built an image, with no keys to manage | cosign with a managed key |
| Scanning and SBOM | Trivy | Vulnerabilities, secrets, configuration and CycloneDX SBOM in one tool | Grype and Syft: a second tool for the same result |
| Kubernetes | k3d | Small k3s cluster in Docker with built-in registry support | kind (fallback), Minikube |
| Packaging | Helm | One chart, a values file per environment | Kustomize |
| GitOps | Argo CD | Applies Git state, reports health, shows drift | Flux: lighter, no built-in UI |
| Telemetry | OpenTelemetry SDK, sent to Jaeger directly (ADR-019) | One instrumentation for metrics and traces | Prometheus client only |
| Metrics and dashboards | Prometheus, Grafana | Verification queries and dashboards | Grafana Cloud: external dependency |
| Infrastructure as Code | OpenTofu | Repositories, rulesets and cluster bootstrap | Terraform |
| Webhook tunnel | cloudflared quick tunnel | Lets GitHub reach a local API without an account | smee.io; polling only |

**Versions.** Exact versions are pinned when a phase first uses a tool, not now. Versions seen during research on 2026-12-30: FastAPI 0.170.6, SQLAlchemy 2.1.10, Pydantic 2.14.4, Procrastinate 3.12.0 (PyPI); Argo CD 3.6.4 ([endoflife.date](https://endoflife.date/argo-cd)); k3d 5.9.0 and kind 0.33.0 ([third-party comparison](https://andrew.ooo/answers/kind-vs-minikube-vs-k3d-vs-k3s-local-kubernetes-2026/)).

## 3. Architecture decision records

**Owner review, 2026-12-30:** ADR-001 to ADR-009 and ADR-011 to ADR-013 accepted with the overall architecture. ADR-010 is replaced by the owner's decision below. ADR-014 is an owner decision. ADR-015 answers a correction the owner asked for.

### ADR-001: Modular monolith

**Decision.** One Python codebase and one image, started as two processes: `api` and `worker`. Modules (registry, pipelines, evidence, policy, approvals, deployments, audit) have separate packages, and import rules are checked in CI.

**Why.** One person maintains it, all modules share transactions, and memory is limited. Microservices would add network failures between parts that must stay consistent.

**Trade-off.** The parts cannot scale separately. At tens of releases a day this does not matter.

### ADR-002: Release and deployment are separate state machines

**Decision.** See [DATABASE_DESIGN.md](DATABASE_DESIGN.md) section 3. A rollback is a new deployment.

**Why.** Failure history stays intact, and rollback time can be measured directly.

### ADR-003: PostgreSQL is the queue; no Redis

**Context.** With Celery and Redis, "save the new state" and "queue the next job" are two writes to two systems. A crash between them leaves a release stuck, or a job for a state that was never saved. The usual fix is an outbox table with a relay process.

**Decision.** Use Procrastinate, which stores jobs in PostgreSQL.

**Tested in Phase 0** against PostgreSQL 16 with Procrastinate 3.12.0:

| Check | Result |
|---|---|
| Transaction rolled back | Neither the row nor the job existed |
| Transaction committed | Both existed |
| Same `queueing_lock` queued twice | Second refused |
| Pick-up delay on an idle local worker | 8 ms (single measurement, not a benchmark) |

**Trade-offs.** Lower throughput than Redis, and a smaller community than Celery. Retries are picked up by polling, so delays are approximate. Jobs run at least once, so handlers must be safe to repeat; that is also true of Celery.

**Way out.** Jobs are queued through a small `JobQueue` interface, which stays even though there is one implementation. Moving to Celery later means adding Redis and an outbox behind it. Redis is not added without a measured need.

### ADR-004: OP.see collects its own evidence

**Context.** The brief says the engine must evaluate actual evidence. A developer who controls a repository also controls its workflow file, so a green check or an uploaded `trivy.json` proves little.

**Decision.** Three layers:

1. Builds run in a **reusable workflow in a separate repository**, `opsee-workflows`. Its identity is recorded in the attestation, and OP.see accepts only that signer, at a reviewed commit, for registered repositories (ADR-015).
2. Test, provenance and SBOM evidence must be **attested and bound to the image digest**.
3. OP.see **scans the image itself**, because vulnerability results change over time and can be checked independently.

**Trade-offs.** Each image is scanned twice, and the worker needs memory for Trivy. Test results still rest on the trusted workflow, because OP.see does not rerun tests. A developer can also write a test that checks nothing; code review covers that, not OP.see.

**Constraint.** Attestations are available on GitHub's free plan for public repositories only ([GitHub docs](https://docs.github.com/actions/security-guides/using-artifact-attestations-to-establish-provenance-for-builds)). All repositories are therefore public, once the publication gate in the security document has passed and the owner has approved creating them.

### ADR-005: Approvals are decided in OP.see, not in n8n

**Context.** If n8n reports "approved by Asha", OP.see must trust n8n to know who Asha is. Anyone who can edit a workflow could approve production.

**Decision.** n8n sends a message containing a link. The approver signs in to OP.see with GitHub and decides there. n8n's token cannot call the decision endpoint.

**Trade-off.** One extra click compared with an approve button in chat.

### ADR-006: Webhooks for speed, reconciliation for correctness

**Context.** GitHub needs an answer within 10 seconds and does not automatically retry failed deliveries. The laptop sleeps, and the tunnel address changes each time it starts.

**Decision.** Every two minutes the worker asks GitHub for runs since its last cursor. Webhooks call the same handler, only sooner. The tunnel is optional, and losing it adds delay but loses no data.

**Trade-off.** Some API calls find nothing. Conditional requests keep these cheap.

### ADR-007: Two GitHub Apps instead of a token

**Decision.** `opsee-reader` has read-only access to application repositories. `opsee-deployer` can write contents only in `opsee-gitops`. Both use installation tokens that expire after an hour.

**Why.** A GitHub App has the same permissions in every repository where it is installed. One App would hold write access to application source code that it never needs. Personal access tokens would tie automation to a person.

### ADR-008: Pin every CI dependency; no `trivy-action`

**Context.** On 19 March 2026 an attacker published a malicious Trivy 0.69.4 and moved 76 of 77 `trivy-action` tags to credential-stealing code. Malicious 0.69.5 and 0.69.6 images followed on Docker Hub ([advisory](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23)).

**Decision.** Keep Trivy, because it is the best fit and was repaired. Call it as a container image pinned by digest. Pin every third-party action to a full commit SHA. Workflows start with `permissions: {}`, `pull_request_target` is banned, and scanning jobs hold no write token.

**First use.** Trivy 0.77.0, `linux/amd64` digest `sha256:2549d88efbca87517ad102cbd43e741624b5ecd04cb86fa17798774f5a80844c`, shown identically by Docker Hub and GitHub's registry. Its signature is still to be checked (task 2.1).

**Trade-off.** Pins need regular updates. Dependabot proposes them and a person reviews them. It does not see the Trivy digest inside the shell step, so that one is updated by hand.

### ADR-009: One k3d cluster, control plane outside it

**Decision.** One single-node k3d cluster with namespaces `opsee-dev`, `opsee-staging` and `opsee-prod-sim`, each with its own Argo CD project, quota and service account. OP.see itself runs in Docker Compose, not in the cluster.

**Why.** One cluster fits in memory. Keeping OP.see outside means it can still record the failure when the cluster is broken.

**Why k3d over kind.** k3s uses SQLite instead of etcd on a single node, and k3d adds registry support. kind is closer to upstream Kubernetes and is the fallback. Charts use only standard APIs so they run on both. The memory saving is an expectation; Phase 5 measures it.

**Trade-off.** Namespaces are weaker isolation than separate clusters. A cluster-wide failure affects every environment. The demo states this openly.

### ADR-010: Self-approval is off, except in a labelled demonstration mode

**Context.** Separation of duties needs two people. This project often has one.

**Decision (owner).**

- The standard policy refuses self-approval. "Self" means the person who wrote the change or requested the deployment.
- A separate demonstration policy can allow it, and only on a server started in demonstration mode.
- Every self-approval is marked in the audit trail, the release page and exports.
- An independent GitHub user can be `release_manager`. The final demonstration uses a friend or classmate with their own account, if available.

**Rule for documentation and demonstrations.** Self-approval is never presented as separation of duties.

**Enforcement.** The database works out whether a decision is a self-approval and ignores what the caller claims.

### ADR-011: Rollback is a new Git commit

**Decision.** To roll back, OP.see commits the previous digest. It does not use Argo CD's own rollback or `git revert`.

**Why.** Git stays the true description of the cluster, and Argo CD's automatic sync would otherwise undo the rollback. Setting a known digest also works when several releases have happened since.

**Condition.** The target must pass the rollback gate (ADR-014).

**Limit.** This restores the application, not its database. Demo applications must keep each schema change compatible with the previous version.

### ADR-012: No service mesh, Vault, Kafka, Kyverno or Argo Rollouts

**Decision.** Left out of v1. SOPS or environment files cover secrets at this scale, Kubernetes' built-in `ValidatingAdmissionPolicy` can require digest-pinned images without another controller, and rolling updates are enough for the acceptance criteria.

**Revisit when** there is a requirement that needs one of them.

### ADR-013: OpenTofu manages GitHub and the local cluster

**Context.** There is no cloud account, so there is no cloud infrastructure to provision.

**Decision.** In Phase 7, OpenTofu manages real things we already use: repositories, rulesets, environments and the cluster bootstrap. CI runs format, validation and tests without credentials. Plan and apply run on the laptop from a saved plan file after review.

**Why not apply in CI.** Managing repositories needs administration rights. That token should not exist in a public repository's CI.

### ADR-014: No rollback to a version with a known critical vulnerability

**Context.** When production breaks, the last good version may since have gained a critical vulnerability. Restoring it is fast but knowingly runs unsafe software. Refusing it may extend the outage. Phase 0 first proposed allowing it.

**Decision (owner).** Refuse it in v1, for automatic and requested rollbacks, in every environment. Open a critical incident that states why no safe rollback is available, and require an authorised person to decide what happens next. There is no exception process in v1; emergency risk exceptions may be considered later.

**Details settled while applying it**

- "Currently known" needs current knowledge. If the target's scan is older than `max_scan_age_hours` and cannot be refreshed, the rollback is refused with reason `scan_unavailable`. This follows the principle that missing information means no.
- Running versions and rollback targets are rescanned daily, so this should be rare.
- OP.see does not switch to another version by itself, because the approver agreed to a specific one.
- `critical_vulnerabilities` and `rollback_critical_vulnerabilities` accept only `block`, so publishing a softer policy cannot become a hidden waiver.

**Trade-off.** Some outages will last longer. The recovery routes are a new fixed release or an older version that passes the gate.

### ADR-015: Trust the workflow by reviewed commit and registered repository

**Context.** `opsee-workflows` is public, and GitHub lets any repository call a public reusable workflow. A signature from it therefore proves how something was built, not that it is ours.

**Decision.** Accept evidence only when the signer workflow, its commit SHA, the source repository, the source commit, the branch and the image digest all match values OP.see already holds. Reviewed workflow commits are listed in `trusted_workflow_versions`.

**Alternative.** A private workflow repository would limit callers, but attestations for private repositories need GitHub Enterprise Cloud, and it would hide the build process from reviewers.

**Trade-off.** Each workflow update needs a review, an approval in OP.see and an update to callers.

**Status.** Checked against documentation. The live test with forged cases is task 2.5.

### ADR-016: Choices made while building Phase 1

**Dependencies wait seven days.** Lock files contain hashes and ignore releases less than a week old, because malicious releases are usually found within days. The first lock attempt had picked a FastAPI version published the same day.

**`httpx2` instead of `httpx`.** Starlette's test client now asks for it. It is published by Pydantic from its own repository with signed provenance, which was checked before use.

**Build once, publish the tested image.** The workflow builds an image, starts it under Kubernetes-like restrictions, saves it, and publishes that same file after checking its hash. The job that runs application code cannot write; the job that can write runs no application code.

**An unclear payment is "unknown", not "failed".** `orders` saves the order before paying and uses the order ID as the idempotency key, so a retry is safe.

**Copied `runtime.py`.** The two services share 270 lines of operational code by copying it, and a check keeps the copies equal. A shared package would need publishing and versioning for two small demos.

### ADR-017: Choices made while building Phase 2

**One attestation action.** `actions/attest` signs provenance, SBOM and our own statements. The separate provenance and SBOM actions were folded into it.

**Policy before publishing.** A blocked image never reaches the registry. "Needs approval" is a mark, not an approval; until Phase 3 nothing acts on it and nothing is deployed.

**Own statement types.** Test and scan results use the types `https://github.com/Soham-o/opsee-workflows/predicate/test-result/v1` and `.../scan-result/v1`.

**Compare, do not only verify.** The script lets `gh` check the signature and then compares every identity in the certificate with known values. Each refusal names its reason, and an outage is an error, never "missing" or "good".

**Forged evidence is not created.** Every signature stays in a public log for ever. Live tests judge genuine evidence against changed expectations.

**Alpine as base image.** Chosen by the owner after a comparison of five bases ([report](PHASE_2_REPORT.md)). The cost is another C library, musl: a dependency without a musl package would have to be compiled.

**Two scanners, one decision.** Trivy cannot see a Python that was compiled into the image, so Grype checks the interpreter. The worse result counts.

### ADR-018: Plain SQL, no ORM and no migration framework

**Decision.** The control plane uses psycopg 3 and SQL files. A small runner applies them in order and refuses an old file that was changed.

**Why.** The most important rules are triggers and constraints in PostgreSQL. An ORM would hide them behind a second description of the same tables, and Alembic cannot generate them. The reference schema in the database document **is** the first migration, and a test keeps both equal.

**Cost.** Queries are written by hand and there is no automatic downgrade. Going back means restoring a backup.

### ADR-019: Traces go straight to Jaeger; logs stay in the containers

**Decision.** No separate OpenTelemetry Collector and no Loki or Tempo. Jaeger 2 receives traces directly (it is built on the Collector). Logs are JSON lines in the containers.

**Why.** One program sends traces and one receives them, so a Collector would only forward. Jaeger used 55 MB in the test. The correlation ID of a release is also its trace ID, and it is in every log line and audit entry, so one ID finds everything.

**Cost.** Traces are kept in memory and are lost when Jaeger restarts. The audit trail is the lasting record. The demo services send no traces; they have correlation IDs, logs and metrics.

### ADR-020: Health is measured per version, and silence is not health

**Decision.** Error rate and latency count only requests that the new digest answered, without health checks and scrapes. Fewer than 20 such requests mean "unknown". Unknown never passes: the deployment waits and fails at its deadline.

**Why.** On the test cluster the old version's good answers first hid the errors of a new one. Probes always succeed and would have hidden them too.

**Cost.** Environments without users need test traffic (`make traffic`).

### ADR-021: The database's first login is not the application's

**Decision.** `migrate` signs in as the owner. API and worker sign in as `opsee_app`, which cannot change the schema, delete history or edit audit entries. Only the worker holds the key that writes to `opsee-gitops`.

### ADR-022: An apply needs the hash of a reviewed plan

**Decision.** `infra/tofu/gate.py` applies only a saved plan whose SHA-256 was merged to `main`. A plan that deletes something is always refused. State and plans are encrypted, and an unencrypted state is refused.

**Limit.** The gate is a tool, not a lock: somebody with the owner's GitHub token can still run `tofu apply` directly.

### ADR-023: One n8n workflow receives, one sends

**Decision.** One workflow checks signature and age for every event. Six know the content. Only one knows the channel (Telegram). Changing the channel changes one file.

**Limit.** An event is marked as sent after the message left. A crash in between sends it twice; it is never lost.

### ADR-024: The Python interpreter is checked in CI, and should be checked by OP.see too

**Context.** OP.see scans every image itself with Trivy, once before the decision and again every day. Trivy lists installed packages. It says nothing about a Python that was compiled into the base image, and that is where all 15 known findings of our images are today. Grype sees them, but runs only in CI.

**What this means.** A build with a critical interpreter finding never gets signed: CI blocks it. But if a critical finding in Python becomes known **after** the build, OP.see's daily scan does not notice it in a running version, and a rollback to that version would not be refused.

**Decision for v1.** Grype stays in CI. The gap is written down here, in the known limitations and in the Phase 3 report.

**Recommended next.** Run the same pinned Grype in the worker and count its findings in the same policy, as CI does. Cost: a second vulnerability database to download and keep up to date, and more memory while scanning. 

**Owner's decision (2026-12-31).** Grype stays in CI only for v1, so that OP.see stays small. Adding it to the worker is a planned improvement after v1.

## 4. Known limitations

| Limitation | Effect |
|---|---|
| Trivy does not see a Python interpreter compiled into the base image | Covered in CI by Grype since Phase 2. **OP.see's own scan uses Trivy only**, so a finding in Python that becomes known after the build is not noticed ([ADR-024](#adr-024-the-python-interpreter-is-checked-in-ci-and-should-be-checked-by-opsee-too)) |
| Single node, no high availability | OP.see stops when the laptop stops; it resumes through reconciliation |
| Demo services keep data in memory | Lost on restart; run one replica of each until task 5.1a |
| Public repositories only | Code, workflow logs and CI reports are visible to everyone |
| Trust in GitHub | A GitHub compromise defeats attestations and sign-in |
| n8n is source-available, not open source | Its licence allows internal use but restricts reselling it as a service |
| Traces live in memory; logs live in the containers (3 × 10 MB each) | Older details are gone; the audit trail stays |
| Rate limits are counted in the API process | They restart with it, and a second API process would count separately |
| Demo workflow runs of one repository are read page by page | More than 1,000 finished runs between two looks would leave the reconciler behind until it catches up |
