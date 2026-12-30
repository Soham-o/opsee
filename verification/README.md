# How the claims are tested

| Folder | What | Needs |
|---|---|---|
| `../tests` | Rules, API, jobs, crashes, permissions, dashboard in a browser | PostgreSQL 16; Chromium for the browser test |
| `e2e` | Acceptance criteria and failures on a real cluster | A disposable k3s, Argo CD's program and the tools named in `stack.py` |
| `phase-4` | Workflows in a real n8n | `N8N_COMMAND` |
| `phase-7` | Plan gate with real OpenTofu; `plan.txt` is the read-only plan of the live rulesets | `tofu` |
| `phase-8` | `load.py`; its numbers are in `load-results.json` | PostgreSQL 16 |
| `phase-0` to `phase-2` | Checks of the design, the first repositories and the base images | See each folder |
| `publication` | Secret and privacy scan of every commit | See its notes |

`e2e/stack.py` says at its top what is real and what is replaced.
