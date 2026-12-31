# OP.see: Phase 6 Report

Date: 2026-12-31. Status: **built and tested. Both dashboards were looked at in a real Grafana 13.4.0.**

| Part | Result |
|---|---|
| Metrics of OP.see and the services in a real Prometheus | Used by the cluster tests to fail and pass deployments |
| Six alert rules | `promtool` tests pass, including that perfect health checks do not hide real errors |
| Error-rate and latency checks | A faulty version failed with `failed checks: metric` on the cluster |
| Prometheus stops answering | The deployment waits; it never passes |
| Too little traffic | "Unknown", never healthy |
| One release, one trace | Evidence, policy, commit and verification found in Jaeger under the release's correlation ID |
| Delivery report | Deployments, lead time, change failure rate, recovery time, self-approvals, each with its raw counts |
| Two Grafana dashboards | Every question of all 15 panels was asked to a real Prometheus that read the running services and OP.see, for each environment. All have data except "Webhooks", which is empty because none came ([values](../verification/phase-6/panels.txt)). **Seen in the pinned Grafana 13.4.0**, see below. |

**Found this way:**

| Finding | Fix |
|---|---|
| The Memory panel had no data: the services did not publish the value | Both services do since 2026-12-31. `prod-sim`: 51 MB (`payments`) and 57 MB (`orders`) |
| After a restart of the worker, "Critical incidents" had no data and "Approvals waiting" showed a zero that nobody had measured, for up to a minute | The worker measures once before its first job |
| The Error rate panel scaled its axis up to 10000% while the rate was zero | The axis now shows at least 0 to 5% and grows when needed |

**How the pages look.** The workspace cannot download Grafana, so a [run on a temporary branch](https://github.com/Soham-o/opsee-workflows/actions/runs/52894319316) of `opsee-workflows` drew them with the pinned images. The branch is deleted. No query failed.

- [Services](images/grafana/services.png): the **real published images** of both services, in `prod-sim` and `staging`. Memory about 47 MiB (`payments`) and 51 MiB (`orders`).
- [Control plane](images/grafana/control-plane.png): **made-up sample numbers**, because OP.see's code is not public. It proves the layout, not the values; those come from the Prometheus test above. "Webhooks" shows "no data", as intended when none came.

Numbers from one test run, not from real use: 5 production deployments, 2 failed on purpose, median recovery 49 seconds.

**Different from the plan:** no Collector and no log storage ([ADR-019](TECHNOLOGY_DECISIONS.md)). The demo services send no traces. The fault modes `slow` and `unhealthy` were tested at the demo services in Phase 1, and only `errors` was tested on the cluster.
