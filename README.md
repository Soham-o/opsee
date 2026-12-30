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
| The published repositories, and the prepared `opsee-gitops` | `repos` |
| Tests on a real cluster, failure and load tests | `verification` |

Read next: [architecture](docs/SYSTEM_ARCHITECTURE.md), [security](docs/SECURITY_AND_THREAT_MODEL.md), [decisions](docs/TECHNOLOGY_DECISIONS.md), [progress and what is not proven](docs/PROGRESS.md).

MIT licence.
