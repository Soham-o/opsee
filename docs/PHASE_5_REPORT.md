# OP.see: Phase 5 Report

Date: 2026-12-31. Status: **built and tested on a real, disposable cluster.** [`opsee-gitops`](https://github.com/Soham-o/opsee-gitops) is published and protected (2026-12-31).

## How it was tested

| Real | Replaced |
|---|---|
| Kubernetes (k3s v1.37.3) with running pods, network rules and admission rules | GitHub and GHCR: a small server in front of a **real Git repository** |
| Argo CD v3.6.6, started as processes because its image could not be downloaded | Results of `gh` and Trivy, read from files |
| OP.see's API and worker as separate processes, PostgreSQL, Prometheus, Jaeger | The demo images use a stand-in base |

**Results: 30 of 30 tests passed, 18 for the acceptance criteria and 12 for failures** ([numbers](../verification/e2e/results/cluster.txt))

| Criterion | What happened on the cluster |
|---|---|
| AC-1 | Both services reached `prod-sim` after one approval; the cluster ran exactly the approved digest |
| AC-2, AC-8 | Critical finding and three kinds of foreign evidence: blocked, nothing deployed |
| AC-3, AC-12 | A new finding after the first approval cancelled both approvals; a rejection stopped the release |
| AC-5 | A change made while OP.see was off was found after about 30 seconds, without a webhook |
| AC-6 | A version that answered with errors only in production was replaced by the old one in about 20 seconds |
| AC-9 | Worker killed with `SIGKILL` between commit and record: one commit, finished after about 3 minutes |
| AC-10 | A commit by somebody else opened an incident |
| AC-13 | Rollback target with a new critical finding: no commit, critical incident, closed only after a recorded decision |
| Network | `orders` reaches `payments` in its own environment and nothing else |
| Cluster rules | A tag, a foreign image and a pod with host access were refused by the cluster itself |

## The published repository

First commit `704ce5f4b09c1745628d6cf551f1ae0a3b351641`; its check `Charts and values` passes on `main`. All digests are empty, so nothing runs until OP.see writes one. Ruleset 30947633, read back: pull request with 0 approvals, `Charts and values` from GitHub Actions only, no deletion, no force push. The only exception is the App `opsee-deployer`; no person has one.

## What only the real cluster showed

| Finding | Fix |
|---|---|
| Argo CD hides pods from OP.see when a project does not list the kinds `Pod` and `ReplicaSet` | Listed, with the reason |
| Good answers of the old version hid the errors of the new one | Measured per digest ([ADR-020](TECHNOLOGY_DECISIONS.md)) |
| The network rule for the node port was not needed | Removed, so fewer sources are allowed |

## Decisions

- **Entry test (5.1):** k3d stays the choice. The cluster with Argo CD used about 1.4 GB here; the laptop must confirm it.
- **Replicas (5.1a):** one replica each. The chart refuses more, because the services keep data in memory.

## Not proven

- Argo CD reading the published `opsee-gitops`.
- k3d itself and `infra/cluster/up.sh`. The manifests were applied to the test cluster by the test, not by this script. **Update 2027-01-01:** the job "Setup rehearsal" in GitHub Actions now runs both, and found three faults that the tests could not see: k3d refused the port settings, OP.see could not reach the cluster on Linux, and the network rules refused OP.see's health check.
- Writing to the real `opsee-gitops` through the `opsee-deployer` App.
- The memory limits on the laptop.
