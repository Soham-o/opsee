# OP.see: Phase 6 Report

Date: 2026-12-31. Status: **built and tested. Every dashboard panel gets data; nobody has seen the pages in Grafana yet.**

| Part | Result |
|---|---|
| Metrics of OP.see and the services in a real Prometheus | Used by the cluster tests to fail and pass deployments |
| Six alert rules | `promtool` tests pass, including that perfect health checks do not hide real errors |
| Error-rate and latency checks | A faulty version failed with `failed checks: metric` on the cluster |
| Prometheus stops answering | The deployment waits; it never passes |
| Too little traffic | "Unknown", never healthy |
| One release, one trace | Evidence, policy, commit and verification found in Jaeger under the release's correlation ID |
| Delivery report | Deployments, lead time, change failure rate, recovery time, self-approvals, each with its raw counts |
| Two Grafana dashboards | Every question of all 15 panels was asked to a real Prometheus that read the running services and OP.see, for each environment. All have data except "Webhooks", which is empty because none came ([values](../verification/phase-6/panels.txt)). **Grafana itself could not be downloaded or built in the workspace, so how the pages look is still open** |

**Found this way:**

| Finding | Fix |
|---|---|
| The Memory panel had no data: the services did not publish the value | Both services do since 2026-12-31. `prod-sim`: 51 MB (`payments`) and 57 MB (`orders`) |
| After a restart of the worker, "Critical incidents" had no data and "Approvals waiting" showed a zero that nobody had measured, for up to a minute | The worker measures once before its first job |

Numbers from one test run, not from real use: 5 production deployments, 2 failed on purpose, median recovery 49 seconds.

**Different from the plan:** no Collector and no log storage ([ADR-019](TECHNOLOGY_DECISIONS.md)). The demo services send no traces. The fault modes `slow` and `unhealthy` were tested at the demo services in Phase 1, and only `errors` was tested on the cluster.
