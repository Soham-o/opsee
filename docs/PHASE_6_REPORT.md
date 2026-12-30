# OP.see: Phase 6 Report

Date: 2026-12-31. Status: **built and tested, except Grafana's own display.**

| Part | Result |
|---|---|
| Metrics of OP.see and the services in a real Prometheus | Used by the cluster tests to fail and pass deployments |
| Six alert rules | `promtool` tests pass, including that perfect health checks do not hide real errors |
| Error-rate and latency checks | A faulty version failed with `failed checks: metric` on the cluster |
| Prometheus stops answering | The deployment waits; it never passes |
| Too little traffic | "Unknown", never healthy |
| One release, one trace | Evidence, policy, commit and verification found in Jaeger under the release's correlation ID |
| Delivery report | Deployments, lead time, change failure rate, recovery time, self-approvals, each with its raw counts |
| Two Grafana dashboards | Generated from code; a test confirms that every OP.see metric they use exists. **Grafana itself could not be downloaded, so nobody has seen them yet** |

Numbers from one test run, not from real use: 5 production deployments, 2 failed on purpose, median recovery 44 seconds.

**Different from the plan:** no Collector and no log storage ([ADR-019](TECHNOLOGY_DECISIONS.md)). The demo services send no traces. The fault modes `slow` and `unhealthy` were tested at the demo services in Phase 1, and only `errors` was tested on the cluster.
