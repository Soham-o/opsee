# OP.see

**OP.see decides whether a build may reach production, and keeps the proof.** It takes a build from GitHub Actions, checks the signatures that show who really built it, applies a written policy, asks a person when the policy says so, deploys through Git, watches the new version, and goes back if it is bad. Every step ends up in an audit trail that shows if somebody changes it later.

[![CI](https://github.com/Soham-o/opsee/actions/workflows/ci.yml/badge.svg)](https://github.com/Soham-o/opsee/actions/workflows/ci.yml) · Python, FastAPI, PostgreSQL · React, TypeScript · Sigstore, Trivy, Argo CD, Prometheus, n8n · MIT

*A portfolio project. It runs on one computer with synthetic data, and "production" is a namespace called `prod-sim`.*

![An eligible release: six of six kinds of evidence verified, nine of nine policy rules passed](docs/images/dashboard/eligible.png)
*The real `payments` image, judged by OP.see: 6 of 6 kinds of evidence verified, 9 of 9 rules passed.*

## Repository map

| Repository | Role | Who may write to `main` |
|---|---|---|
| **opsee** (you are here) | The control plane: policy, approvals, audit trail, dashboard | Pull request |
| [opsee-workflows](https://github.com/Soham-o/opsee-workflows) | The one trusted build: test, scan, publish, sign | Pull request |
| [opsee-demo-payments](https://github.com/Soham-o/opsee-demo-payments) | Demo service: payments | Pull request |
| [opsee-demo-orders](https://github.com/Soham-o/opsee-demo-orders) | Demo service: orders, calls payments | Pull request |
| [opsee-gitops](https://github.com/Soham-o/opsee-gitops) | What should run in each environment | Pull request, and the App `opsee-deployer` for image digests |

**Why five and not one?** GitHub gives Apps their permissions per repository.

- **The key that deploys cannot touch code.** `opsee-deployer` can write to `opsee-gitops` and nowhere else.
- **The key that reads cannot deploy.** `opsee-reader` can only read, and only the two demo services.
- **A service cannot change how it is built.** It calls `opsee-workflows` at one reviewed commit, and OP.see refuses every other commit.
- **No loops.** A deployment is a commit in `opsee-gitops`, so it never starts a new build.

## How it fits together

```mermaid
flowchart TB
    subgraph github["GitHub"]
        services["opsee-demo-payments<br/>opsee-demo-orders"]
        workflow["opsee-workflows<br/>test, scan, sign"]
        registry["GHCR images<br/>and public signatures"]
        gitops["opsee-gitops"]
        services -- "call at a pinned commit" --> workflow
        workflow -- "OIDC, no stored keys" --> registry
    end
    subgraph local["One computer"]
        api["API and dashboard<br/>holds no App key"]
        db[("PostgreSQL<br/>state, jobs, audit")]
        worker["Worker<br/>holds both App keys"]
        n8n["n8n: messages<br/>can decide nothing"]
        api --- db --- worker
        worker -- "signed events" --> n8n
    end
    subgraph cluster["Kubernetes"]
        argo["Argo CD"] --> env["dev, staging, prod-sim"]
    end
    services -- "opsee-reader: read only" --> worker
    registry -- "verify and scan again" --> worker
    worker -- "opsee-deployer: contents of this one repository" --> gitops
    gitops -- "read" --> argo
    env -- "health and metrics" --> worker
    person(["Release manager"]) -- "GitHub sign-in" --> api
```

## How the release gate works

```mermaid
flowchart TB
    build["Signed build on main"] --> collect["Verify six kinds of evidence"] --> gate{{"9 rules"}}
    gate -- "missing, invalid or bad" --> blocked["Blocked"]
    gate -- "all clear, or only findings<br/>that need an approval" --> early["Eligible: dev, then staging<br/>rules and health checked each time"]
    early --> approve{{"Release manager approves<br/>exactly this image?"}}
    approve -- "no, or too late" --> stopped["Stopped"]
    approve -- "yes" --> again{{"Same 9 rules again"}}
    again -- "something changed" --> stopped
    again -- "still fine" --> prod["prod-sim"] --> watch{{"Healthy?"}}
    watch -- "yes" --> released["Released"]
    watch -- "no" --> target{{"Last good version still safe?"}}
    target -- "yes" --> back["Rolled back"]
    target -- "no" --> human["Critical incident:<br/>a person decides"]
```

| | The nine rules | If it fails |
|---|---|---|
| 1–3 | Build provenance, test result and SBOM are signed by the trusted workflow | Blocked |
| 4 | No secrets | Blocked |
| 5 | No critical vulnerabilities | Blocked |
| 6–8 | No high or unrated vulnerabilities, no high configuration findings | Needs an approval |
| 9 | The scan is less than 24 hours old | Blocked |

A missing answer counts against the release. Approving your own work is refused, or clearly marked in a demonstration.

## What it looks like

**A genuine signature is not enough.** Both images below are real and correctly signed. Before `orders` was checked, the commit of the build workflow was revoked in OP.see, so its evidence no longer counts.

![Release list: payments is eligible, orders is blocked with the reasons](docs/images/dashboard/releases.png)

<details><summary><b>The blocked release in detail</b></summary>

![Blocked release: one of six kinds of evidence verified](docs/images/dashboard/blocked.png)

</details>

*OP.see's own code and dashboard with the genuine signatures and scan reports of our published images, in a test workspace on 2026-12-31.*

**Both demo services in Grafana.** Live values of the published images during a test run in GitHub Actions:

![Grafana: error rate, response time, requests and memory of both services](docs/images/grafana/services.png)

<details><summary><b>OP.see's own Grafana page (sample numbers)</b></summary>

**These numbers are made up.** The picture shows the layout only.

![Grafana: layout of the control plane page with sample numbers](docs/images/grafana/control-plane.png)

</details>

## Measured

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/charts/speed-dark.svg"><img alt="95th percentile: webhooks 86 ms of 1,000 allowed; slowest read 101 ms of 300 allowed" src="docs/images/charts/speed-light.svg"></picture>

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/charts/recovery-dark.svg"><img alt="Recovery: 196 seconds after the worker was killed during a commit, 11 to 24 seconds for all other parts, 600 allowed" src="docs/images/charts/recovery-light.svg"></picture>

From one run in a cloud workspace, not from real use. Drawn by [a script](verification/phase-8/charts.py) from the stored [load](verification/phase-8/load-results.json) and [cluster](verification/e2e/results/cluster.txt) results. More in the [test report](docs/PHASE_8_REPORT.md).

## What is proven, and what is still open

| | |
|---|---|
| ✅ **With the real GitHub** | Signed images of both services. OP.see signed in, found six real builds, called four signed ones eligible and blocked two unsigned ones |
| ✅ **Tested on a disposable cluster,** with stand-ins for GitHub | Approval, deployment, bad version and way back, somebody else's change, a crash of the worker and the database: 30 of 30 tests |
| ⬜ **Still open** | A deployment with the real accounts. A message through n8n to a real chat. A security review by somebody independent |

One person built this with an AI assistant. No AI takes part in any decision OP.see makes. All details: [progress](docs/PROGRESS.md).

## Start

| I want to | Read |
|---|---|
| Try OP.see alone, without a cluster | [First test](docs/runbooks/first-test.md) |
| Set up everything | [Setup](docs/runbooks/setup.md) |
| Fix a problem | [When something is wrong](docs/runbooks/operations.md) · [Backup](docs/runbooks/backup.md) |
| Understand the design | [Architecture](docs/SYSTEM_ARCHITECTURE.md) · [Security](docs/SECURITY_AND_THREAT_MODEL.md) · [Decisions](docs/TECHNOLOGY_DECISIONS.md) |

`make help` lists all commands.

<details><summary><b>Folders</b></summary>

| Part | Folder |
|---|---|
| Control plane | `src/opsee` |
| Dashboard | `dashboard` |
| n8n workflows | `automation/n8n` |
| Prometheus, Grafana, Jaeger | `observability` |
| GitHub settings as code, local cluster | `infra` |
| Copies of the other four repositories, for tests | `repos` |
| Cluster, failure and load tests | `verification` |

</details>

MIT licence.
