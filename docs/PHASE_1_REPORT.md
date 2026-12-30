# OP.see: Phase 1 Report

Date: 2026-12-30. Status: **code complete, not finished.** The remaining steps need GitHub repositories, which need the owner's approval.

## 1. What exists

| Folder | Becomes repository | Contents |
|---|---|---|
| `repos/opsee-demo-payments` | `opsee-demo-payments` | Payments service, tests, Dockerfile, locked dependencies |
| `repos/opsee-demo-orders` | `opsee-demo-orders` | Orders service, synthetic order generator, contract test |
| `repos/opsee-workflows` | `opsee-workflows` | The trusted build workflow |

`opsee` itself and `opsee-gitops` (Phase 5) are the other two of the five.

## 2. Results

| Check | Result | Where it ran |
|---|---|---|
| `payments`: format, lint, strict types, tests | 34 tests pass, 97% coverage | Cloud workspace |
| `orders`: same, with the contract test | 41 tests pass, 98.9% coverage | Cloud workspace |
| Two real processes over HTTP, including outages | 14 of 14 | Cloud workspace |
| Shell steps of the workflow, including attacks | 31 of 31 | Cloud workspace, **stand-in base image** |
| Workflow lint: `actionlint`, `zizmor` (strictest setting) | No findings | Cloud workspace |
| Consistency between repositories | 6 of 6 | Cloud workspace |
| Idle memory of each container | 35 and 38 MB of a 96 MB limit | Cloud workspace |

Commands and output are in [verification/phase-1](../verification/phase-1/README.md).

Nothing was installed or run on the laptop except Git and a syntax check. The assistant's shell there has Python 3.10, and the project needs 3.12; with 4.1 GB of memory free, running the checks elsewhere was also lighter.

## 3. Not proven yet

| Item | Why | Resolved by |
|---|---|---|
| The pinned base image | Docker Hub cannot be reached from the cloud workspace. The digest was read from Docker Hub's page and has not been pulled. A wrong digest fails the build | First CI run |
| The workflow on GitHub: permissions, conditions, artifacts | Only its shell steps were run | First CI run |
| Publishing to GHCR, and reading the digest after a push | Needs a repository and approval | First push to `main` |
| A pull request cannot publish | Written and linted, not observed | First pull request |

## 4. Definition of done

| Condition | Status |
|---|---|
| A merge publishes an image with a known digest | Waiting for repositories |
| A pull request runs tests but cannot publish | Waiting for repositories |
| A failing test prevents the image | Written (`image` needs `test`); to be observed in CI |

FR-3.1 is therefore **not** complete.

## 5. Found on the way

1. **Idempotency across replicas.** `payments` keeps its keys in memory. With two replicas, a retry could reach the other one and pay twice. The memory plan assumed two replicas in `prod-sim`. Task 5.1a now covers this.
2. **Free memory.** 4.1 GB is too little for the planned Phase 5 mode. See the infrastructure document, section 4.4.

## 6. Next

1. Review the branch `phase-1-demo-apps`.
2. Run the publication gate (security document, section 11). One of its two secret scanners has been run; the second has not.
3. With approval: create the repositories, replace the `OWNER` and commit placeholders in both `ci.yml` files, and watch the first runs.
