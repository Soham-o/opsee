# OP.see: Phase 2 Report

Date: 2026-12-30. Status: **in progress.** Scanning, signing and verification are written and tested. Nothing has been signed yet. Three pull requests wait for the owner.

## 1. A failing test stops the image and the merge

[Pull request 1](https://github.com/Soham-o/opsee-demo-payments/pull/1) in `opsee-demo-payments` had one test that failed on purpose. It was closed without merging. [Run](https://github.com/Soham-o/opsee-demo-payments/actions/runs/52779529668):

| Check | Result |
|---|---|
| `release-build / Check request` | Passed |
| `release-build / Lint, types and tests` | **Failed**, on that test only (34 others passed) |
| `release-build / Build and start image` | **Skipped** |
| `release-build / Publish by digest` | **Skipped** |
| Merging | **Blocked** by "Protect main". GitHub: "Required checks failing" |

Publishing never runs on a pull request, so its skip alone proves little. The proof is that no image was built, because publishing needs one.

## 2. Smaller base images

[One run](https://github.com/Soham-o/opsee-demo-payments/actions/runs/52779782049) on a temporary branch, with the same Trivy 0.77.0 for all. Sizes are the compressed base image. Findings count each affected package.

| | slim-trixie (now) | slim-bookworm | **alpine** | distroless Debian 13 | Chainguard |
|---|---|---|---|---|---|
| Size | 43 MB | 45 MB | **18 MB** | 23 MB | 27 MB |
| `payments` image | 47 MB | 49 MB | **21 MB** | 26 MB | 30 MB |
| Python | 3.12.16 | 3.12.16 | **3.12.16** | 3.13.5 | 3.15.3 |
| Critical | 0 | **2** | 0 | 0 | 0 |
| High (fixable) | 53 (0) | 87 (0) | **4 (4)** | 51 (0) | 0 |
| Medium (fixable) | 92 (5) | 191 (5) | 11 (11) | 170 (0) | 0 |
| Low (fixable) | 72 (1) | 121 (1) | 4 (4) | 58 (0) | 0 |
| Unknown (fixable) | 42 (0) | 38 (0) | 1 (1) | 25 (0) | 0 |
| Both services as user 10001, read-only, no capabilities, 96 MB | Pass | Pass | Pass | Pass | Pass |
| Test suites on that Python (34 and 41 tests) | Pass | Pass | Pass | Pass | Pass |
| Shell inside | Yes | Yes | Yes | No | No |
| Pinned by digest | Yes | Yes | Yes | Yes | Yes, but the free tier offers only `latest` |

**The counts are not fully comparable.** Trivy sees installed packages. The official Python images (slim, alpine) compile Python themselves, so Trivy reports nothing about the interpreter. Distroless installs Python as a Debian package: 20 of its 51 high findings are about Python itself. A low number for slim or alpine does not mean its Python has no known problems.

**Recommendation: alpine.** It keeps Python 3.12, needs no account, and every current finding already has a fix, so a rebuilt base image clears them. With Debian, no high or unknown finding has a fix. Its weak point is another C library (musl): a future dependency without a musl package would have to be compiled.

**Chainguard** has zero findings, but its free `latest` moves to new Python versions by itself (now 3.15), and the image was one day old, against our seven-day rule. **Docker Hardened Images** were not tested: they need a Docker account, and so a secret in CI.

## 3. The 42 findings of unknown severity

The comparison scanned the same base image digest again and found the same counts, so they can be named without the first run's report. They are 34 advisories. None has a fix in Debian 13 yet.

| Component | Advisories | Findings | Why unrated |
|---|---:|---:|---|
| SQLite | 18 | 18 | Published 24 to 30 December 2026 |
| OpenSSL | 4 | 12 (three packages each) | Published 29 December 2026 |
| libseccomp | 7 | 7 | Temporary Debian numbers, no CVE yet |
| xz | 3 | 3 | Temporary Debian numbers, no CVE yet |
| Perl | 2 | 2 | No details published yet |

Neither service uses SQLite, Perl, libseccomp or xz directly. This lowers the risk but does not rate the findings: they still need approval. The full list is in [slim-trixie-current.txt](../verification/phase-2/base-images/slim-trixie-current.txt).

## 4. The new build workflow

[Pull request 1](https://github.com/Soham-o/opsee-workflows/pull/1) in `opsee-workflows`, commit `c8b2ce45e0c3dd4b83e6c98bd2f4e2aa31c4a4e8`.

- **Scan and policy** runs before publishing. Critical vulnerabilities and secrets stop the build. High, unknown and high configuration findings mark it "needs approval". An empty report fails.
- **Sign evidence** is the only job that can sign. It runs no application code and signs four statements for the published digest: provenance, SBOM, test result, scan result.
- **Action:** `actions/attest` v4.2.2, `1e69f48acb82d1966a394da916b4c1698aa569d6`. It replaces the separate provenance and SBOM actions.
- **Trivy** stays a container pinned by digest. It gets no token and no Docker socket.

| Check | Result |
|---|---|
| Tests of the policy, the evidence hashes and the verification script | 53 of 53 |
| Deliberately vulnerable image (Django 2.2), built in CI, never published | Blocked |
| Planted secret | Blocked; its text is in no log or report |
| Genuine signature from a stranger (GitHub's own CLI project) | Refused: wrong workflow, commit, repository and digest |
| Real run in [`payments`](https://github.com/Soham-o/opsee-demo-payments/actions/runs/52782220369) and [`orders`](https://github.com/Soham-o/opsee-demo-orders/actions/runs/52782242961) | Passed, "needs approval"; publish and sign skipped |

### Eight kinds of bad evidence

| Case | Unit test | Live |
|---|:-:|---|
| Wrong signer, unregistered caller, unreviewed workflow commit, wrong digest | Yes | Shown with the stranger's signature; on our own images after the first signing |
| Wrong branch, missing attestation, wrong source commit | Yes | After the first signing |
| Self-hosted runner | Yes | **Not possible.** The project has no such runner |

After the first signing, the live check judges our genuine evidence against changed expectations. It does not create forged signatures, because each would stay in the public log for ever.

## 5. Waivers

Designed, not built: [WAIVER_DESIGN.md](WAIVER_DESIGN.md).

## 6. Not proven yet

- Signing, and checking our own evidence. Both need the first signed image.
- Whether a caller's extra job can replace evidence in a real run. The hash check is tested on its own.

## 7. Waiting for the owner

1. Merge pull request 1 in `opsee-workflows` with **a merge commit**, so that the pinned commit keeps its number.
2. Choose the base image.
3. Before merging the [`payments`](https://github.com/Soham-o/opsee-demo-payments/pull/2) and [`orders`](https://github.com/Soham-o/opsee-demo-orders/pull/2) pull requests: confirm the first permanent public signatures.
4. Then the new required checks, defined in [verification/phase-2/rulesets](../verification/phase-2/rulesets).
5. Delete two leftover branches in `opsee-demo-payments`: `test/failing-test-proof` and `test/base-images`. The assistant's connection was refused permission to delete branches.
