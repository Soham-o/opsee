# OP.see: Phase 2 Report

Date: 2026-12-31. Status: **the images are built, signed and checked live; not yet accepted by the owner.** One correction to the checking script waits in a pull request ([section 6](#6-live-result-2026-12-31)).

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

| | slim-trixie (before) | slim-bookworm | **alpine** | distroless Debian 13 | Chainguard |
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

**Chosen by the owner on 2026-12-30: alpine.** It keeps Python 3.12, needs no account, and every current finding already has a fix, so a rebuilt base image clears them. With Debian, no high or unknown finding has a fix. Its weak point is another C library (musl): a future dependency without a musl package would have to be compiled.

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

### Result with alpine

Both services now use `python:3.12.16-alpine3.25@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc`. The build upgrades Alpine's packages, and `pip` is removed from the final image because nothing uses it there.

| | Debian slim | Alpine, first try | Alpine, final |
|---|---:|---:|---:|
| Critical | 0 | 0 | **0** |
| High | 53 | 0 | **0** |
| Unknown | 42 | 0 | **0** |
| Medium | 92 | 16 | **11** |
| Low | 72 | 5 | **4** |
| Decision | Needs approval | Clear | **Clear** |

The 15 remaining findings are all in the Python 3.12.16 interpreter. Their fixes exist only in newer Python lines (3.13 and later), so they need a Python upgrade, not a rebuild. Memory in use after start: 35 MB (`payments`) and 39 MB (`orders`).

Runs: [`payments`](https://github.com/Soham-o/opsee-demo-payments/actions/runs/52790746087), [`orders`](https://github.com/Soham-o/opsee-demo-orders/actions/runs/52790765382).

**One consequence.** `apk upgrade` takes whatever is newest on the day of the build. Two builds of the same commit can therefore differ. The digest, SBOM and scan of each image still describe exactly what is in it.

## 4. The new build workflow

[Pull request 1](https://github.com/Soham-o/opsee-workflows/pull/1) in `opsee-workflows`, commit `4390ef46921bba33d44e9ac70981c13fc1fdf0c2`.

- **Scan and policy** runs before publishing. Critical vulnerabilities and secrets stop the build. High, unknown and high configuration findings mark it "needs approval". An empty report fails.
- **A second scanner covers Trivy's blind spot.** Trivy sees installed packages and says nothing about a Python that was compiled into the image. Grype recognises the interpreter itself. Its findings count in the same decision, and the build fails if Grype does not find Python in the image, so the gap cannot reopen unnoticed.
- **Sign evidence** is the only job that can sign. It runs no application code and signs four statements for the published digest: provenance, SBOM, test result, scan result.
- **Action:** `actions/attest` v4.2.2, `1e69f48acb82d1966a394da916b4c1698aa569d6`. It replaces the separate provenance and SBOM actions.
- **Trivy** (0.77.0) and **Grype** (0.124.0) are containers pinned by digest. They get no token and no Docker socket. The Grype digest was read from its Docker Hub page only; unlike Trivy's, it was not confirmed by a second source.

| Check | Result |
|---|---|
| Tests of the policy, the evidence hashes and the verification script | 59 of 59 |
| Self-test in CI with real images | 6 of 6 |
| Deliberately vulnerable image (Django 2.2), built in CI, never published | Blocked |
| Planted secret | Blocked; its text is in no log or report |
| Genuine signature from a stranger (GitHub's own CLI project) | Refused: wrong workflow, commit, repository and digest |
| Real run in both demo repositories | Passed, "clear"; publish and sign skipped, as intended on a pull request |

### Eight kinds of bad evidence

| Case | Unit test | Live |
|---|:-:|---|
| Wrong signer, unregistered caller, unreviewed workflow commit, wrong digest | Yes | Shown, with the stranger's signature and on our own images |
| Wrong branch, missing attestation, wrong source commit | Yes | Shown on our own images |
| Self-hosted runner | Yes | **Not possible.** The project has no such runner |

The live check judges our genuine evidence against changed expectations. It does not create forged signatures, because each would stay in the public log for ever.

## 5. Waivers

Designed, not built: [WAIVER_DESIGN.md](WAIVER_DESIGN.md).

## 6. Live result, 2026-12-31

| | `payments` | `orders` |
|---|---|---|
| Merge commit | `584ba0411c233d16a742acec7129cb97b105ed4e` | `9cd89969a7e9bbbc6455a35394c77b1c3e6d0c36` |
| Run on `main` | [52878708731](https://github.com/Soham-o/opsee-demo-payments/actions/runs/52878708731) | [52878777507](https://github.com/Soham-o/opsee-demo-orders/actions/runs/52878777507) |
| Image digest | `sha256:5813565f39dd0eb227213a6cb1433e4a1340cc09207d18da6e58cc910c6ca5c0` | `sha256:1bd14d676bb671ee5f6ba9e9e51b230e906b7a8fadaba67e7509b0edf9eb473f` |
| Critical, high, unknown | 0, 0, 0 | 0, 0, 0 |
| Medium, low (all found by Grype in Python 3.12.16) | 11, 4 | 11, 4 |
| Secrets; decision | 0; clear | 0; clear |
| Tests; parts in the SBOM | 34; 54 | 41; 57 |
| Signed statements (public log) | 4 (4658409511, 4658410690, 4658411300, 4658412170) | 4 (4658424485, 4658425261, 4658425883, 4658426193) |
| Check of our own evidence | [Accepted](https://github.com/Soham-o/opsee-workflows/actions/runs/52879862906) | [Accepted](https://github.com/Soham-o/opsee-workflows/actions/runs/52879865212) |
| Seven changed expectations | All refused | All refused |

**Signing works without `contents: read`.** A review comment had said that it would fail.

**The first live check failed, and the fault was ours.** [Both](https://github.com/Soham-o/opsee-workflows/actions/runs/52879271813) [runs](https://github.com/Soham-o/opsee-workflows/actions/runs/52879273998) ended with `verifying with issuer "sigstore.dev"`, exit code 2. A reusable workflow signs with its own identity, and `gh` has to be told which one. Without that, it looks for a signer in the calling repository. The script refused genuine evidence; it never accepted wrong evidence. The accepted results above come from the correction in [pull request 3](https://github.com/Soham-o/opsee-workflows/pull/3), run from its branch. OP.see's own copy had the same fault and is corrected too. The stand-in for `gh` in our tests had been more tolerant than the real one; it now refuses in the same way.

**Personal address.** The merge commit `44e0135` in `opsee-workflows` shows the owner's personal e-mail address, because GitHub used the account's setting at that time and this was not checked first. The owner decided to leave it: removing it would need a rewrite of public history. The two later merges use the no-reply address.

**Still not proven:** whether a caller's extra job can replace evidence in a real run. The hash check is tested on its own.

## 7. Problems fixed on the way

| Problem | Attempts | Fix |
|---|---:|---|
| Self-test failed: base image not downloaded; `gh` checksum file is not signed | 2 | Pull first; check the signed archive instead |
| Alpine findings in unused `pip` | 2 | Upgrade packages; then remove `pip` from the final image |
| Our own secret scan reported checksums and a variable name | 4 | Moved checksums to files and renamed variables. No new exception |
| Live check refused our genuine signatures | 1 | Name the signing workflow; stricter than before |
| The one known false alarm was matched by line number and reappeared after edits | 1 | Matched by kind, file and text. An exception that no longer matches anything is now reported as an error |

No policy was weakened, no test skipped and nothing force-pushed.

## 8. Required checks

Set on 2026-12-31 and read back. All accept results from GitHub Actions only (15368), nobody may bypass them.

| Repository | Required on `main` |
|---|---|
| `opsee-workflows` | `Lint and test`, `Policy self-test` |
| `opsee-demo-payments`, `opsee-demo-orders` | `release-build /` `Check request`, `Lint, types and tests`, `Build and start image`, `Scan and policy` |

## 9. Waiting for the owner

1. [Pull request 3](https://github.com/Soham-o/opsee-workflows/pull/3) in `opsee-workflows`: the corrected check.
2. Pull request 3 in [`payments`](https://github.com/Soham-o/opsee-demo-payments/pull/3) and [`orders`](https://github.com/Soham-o/opsee-demo-orders/pull/3): the memory metric for Grafana. **Merging publishes new images and new permanent signatures.**
3. Acceptance of Phase 2.
