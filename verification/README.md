# How the claims are tested

| Folder | What | Needs |
|---|---|---|
| `../tests` | Rules, API, jobs, crashes, permissions, dashboard in a browser | PostgreSQL 16; Chromium for the browser test |
| `e2e` | Acceptance criteria and failures on a real cluster | `e2e/setup.sh` on a throwaway Linux machine; runs in [Integration](../.github/workflows/integration.yml) |
| `phase-3` | `real_data.py`: real GitHub runs, signatures and scans through OP.see's own code; result in `real-data.txt` | Answers collected in GitHub Actions |
| `phase-4` | Workflows in a real n8n | `N8N_COMMAND`, or the pinned image through `in-docker.sh`; runs in Integration |
| `phase-6` | `panels.py`: every question of the Grafana dashboards, asked to a running Prometheus | Prometheus with data |
| `phase-7` | Plan gate with real OpenTofu; `plan.txt` is the read-only plan of the live rulesets | `tofu` |
| `phase-8` | `load.py`; its numbers are in `load-results.json` | PostgreSQL 16 |
| `phase-0` to `phase-2` | Checks of the design, the first repositories and the base images | See each folder |
| `publication` | Secret and privacy scan of every commit | See its notes |

`e2e/stack.py` says at its top what is real and what is replaced.
