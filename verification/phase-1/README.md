# Phase 1 verification

**Do not run all of this on the laptop.** The owner's limits allow single lightweight checks there. The rest is for CI or a cloud workspace.

| Check | Command | Weight |
|---|---|---|
| One service: format, lint, types, tests | In `repos/opsee-demo-<service>`: `ruff format --check . && ruff check . && mypy && pytest --cov` | Light; Python 3.12+ and `requirements-dev.txt` |
| Repository consistency | `python verification/phase-1/consistency.py` | Light |
| Workflow lint | `actionlint repos/*/.github/workflows/*.yml` and, in `repos/`, `zizmor --offline --persona pedantic opsee-*` | Light |
| Two real services over HTTP | `python verification/phase-1/two_services.py` | Two processes: not on the laptop |
| Shell steps of the trusted workflow | `python verification/phase-1/workflow_steps.py` | Builds images: not on the laptop |

`results/` holds the actual output of the recorded run.

The recorded container run used `BASE_IMAGE=opsee-standin:py312`, a stand-in made from the cloud workspace's own Python 3.12, because Docker Hub cannot be reached from there. It shows that the Dockerfiles and the start-up check work. It does **not** show that the pinned base image works. The first CI run must do that.

The tests of the scan policy, signing and evidence checks are in `repos/opsee-workflows/tests` and run in that repository's CI.
