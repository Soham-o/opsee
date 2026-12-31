# OP.see

OP.see decides whether a build may reach production, and keeps the proof.

It takes a build from GitHub Actions, checks who really built it, applies a written policy, asks a person when the policy says so, deploys through Git, watches the result, and goes back if the new version is bad. Every step ends up in an audit trail that shows if somebody changes it later.

**This is a portfolio project.** It runs on one computer with synthetic data. "Production" is a namespace called `prod-sim`.

| Question | Answer in OP.see |
|---|---|
| Was this image built by our reviewed workflow from our code? | Signed evidence, checked against a list of trusted commits |
| Is it safe enough? | A policy as code. A missing or failed check counts against the release |
| Who allowed it? | Approvals bound to the exact image. Approving your own work is refused, or clearly marked in a demonstration |
| Does it work? | Health, error rate and speed of exactly this version |
| What if it fails? | Back to the last good version, unless that one has become dangerous. Then a person decides |

## What is proven, and what is not

| | |
|---|---|
| Works with the real GitHub | Signed images of both demo services; OP.see signed in, found six real builds, called four signed ones eligible and blocked two unsigned ones |
| Tested on a real, disposable cluster with stand-ins for GitHub | Approval, deployment, failed version and way back, somebody else's change, crash of every part: 30 of 30 tests |
| Not done yet | A deployment with the real accounts, and a message through n8n to a real chat |

One person built this with an AI assistant. Approvals of one's own work are marked as such, and nobody independent has reviewed the security. Details: [progress](docs/PROGRESS.md), [test report](docs/PHASE_8_REPORT.md).

The other parts are public too: [build workflow](https://github.com/Soham-o/opsee-workflows), [payments](https://github.com/Soham-o/opsee-demo-payments), [orders](https://github.com/Soham-o/opsee-demo-orders), [desired state](https://github.com/Soham-o/opsee-gitops).

![Grafana with both demo services](docs/images/grafana/services.png)

## Start

[Setup](docs/runbooks/setup.md) · [When something is wrong](docs/runbooks/operations.md) · [Backup](docs/runbooks/backup.md)

`make help` lists all commands.

## How it fits together

| Part | Folder |
|---|---|
| Control plane: Python, FastAPI, PostgreSQL | `src/opsee` |
| Dashboard: React, TypeScript | `dashboard` |
| Messages: n8n workflows. They inform and can decide nothing | `automation/n8n` |
| Monitoring: Prometheus, Grafana, Jaeger | `observability` |
| GitHub settings and the local cluster | `infra` |
| Copies of the four published repositories | `repos` |
| Tests on a real cluster, failure and load tests | `verification` |

Read next: [architecture](docs/SYSTEM_ARCHITECTURE.md), [security](docs/SECURITY_AND_THREAT_MODEL.md), [decisions](docs/TECHNOLOGY_DECISIONS.md), [progress and what is not proven](docs/PROGRESS.md).

MIT licence.
