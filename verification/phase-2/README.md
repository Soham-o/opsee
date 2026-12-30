# Phase 2 verification

| Folder | Contents |
|---|---|
| `failing-test/` | Result of the pull request whose test failed on purpose |
| `base-images/` | Dockerfile, workflow and script of the comparison, and its output for each candidate (`FACT` lines are measurements, `ITEM` lines are critical, high and unknown findings) |
| `rulesets/` | Proposed protection of `main` with the new required checks. Not active until the owner approves |

All of it ran in GitHub's CI. None of it is meant for the laptop.
