# OP.see: Phase 1 Report

Date: 2026-12-30. Status: **done except branch protection and the owner's acceptance.** The repositories exist and the first CI runs passed.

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
| Consistency between repositories | 7 of 7 | Cloud workspace |
| Idle memory of each container | 35 and 38 MB of a 96 MB limit | Cloud workspace |

Commands and output are in [verification/phase-1](../verification/phase-1/README.md).

Nothing was installed or run on the laptop except Git and a syntax check. The assistant's shell there has Python 3.10, and the project needs 3.12; with 4.1 GB of memory free, running the checks elsewhere was also lighter.

## 3. First CI runs

| | `payments` | `orders` |
|---|---|---|
| Run | [52774993393](https://github.com/Soham-o/opsee-demo-payments/actions/runs/52774993393), all five jobs passed | [52775477482](https://github.com/Soham-o/opsee-demo-orders/actions/runs/52775477482), all five jobs passed |
| Source commit | `d70f73b50dce2d77919316a376cd1618dd999b4d` | `641ac5b35ae28defaff4450494c9e5ed95a88f4f` |
| Image digest | `sha256:e6d4af4ec7d2bd2c44d8ed71586a51ea0cb7df9eaec6e9f2a08a5f6deb517639` | `sha256:baf21c8e3adb5baa25b6301ae65f07d9d279e5df00e42da17aabd2c10078bf04` |
| Package | `ghcr.io/soham-o/opsee-demo-payments`, public | `ghcr.io/soham-o/opsee-demo-orders`, public |
| Memory after start | 38.6 of 96 MB | 37.9 of 96 MB |

Both call `opsee-workflows` at `002668c8dab4840279fe32d12add2ff0e16c71e7`. The logs show the token rights GitHub granted: only the publish job had `packages: write`. The logs contain no credentials or personal details.

**A pull request cannot publish.** Dependabot opened [a pull request](https://github.com/Soham-o/opsee-demo-orders/pull/1) in `orders`. [Its run](https://github.com/Soham-o/opsee-demo-orders/actions/runs/52775638859) tested and built; the publish job was skipped.

### Vulnerabilities (Trivy 0.77.0, temporary report)

Counted once per advisory and package. The base image and both published images have the same counts, so the added dependencies brought no findings.

| Severity | Findings | Fix available |
|---|---:|---:|
| Critical | 0 | 0 |
| High | 53 (16 distinct advisories) | 0 |
| Medium | 92 | 5 |
| Low | 72 | 1 |
| **Unknown** | **42** | 0 |

150 distinct advisories in total. All high findings are in Debian packages, not in Python packages.

**"No critical" is not certain yet.** Nobody has rated the 42 unknown findings, and any of them could later be rated critical. This report does not approve the images.

## 4. Definition of done

| Condition | Status |
|---|---|
| A merge publishes an image with a known digest | Shown for a push to `main` |
| A pull request runs tests but cannot publish | Shown |
| A failing test prevents the image | Written (`image` needs `test`); not observed yet |

## 5. Found on the way

1. **Idempotency across replicas.** `payments` keeps its keys in memory. With two replicas, a retry could reach the other one and pay twice. The memory plan assumed two replicas in `prod-sim`. Task 5.1a now covers this.
2. **Free memory.** 4.1 GB is too little for the planned Phase 5 mode. See the infrastructure document, section 4.4.

## 6. Before Phase 2

1. **Decide how the policy treats unknown severity.** The policy has no rule for it. Counting unknown as "not critical" would be a silent gap.
2. **Name the 42 unknown findings.** The temporary report lists only critical and high ones in the log; the full list is in the run artifact `vulnerability-report`, kept until 2027-01-29.
3. **Protect `main`** in all three repositories (task 1.8).
4. Replace the temporary report with enforced scanning (task 2.2).
