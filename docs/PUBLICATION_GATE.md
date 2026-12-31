# OP.see: Publication Gate

Date: 2026-12-30. Status: **passed. Three repositories were created on 2026-12-30 with the owner's approval.** `opsee` itself was checked again on 2026-12-31 for its own publication, see section 7.

## 1. Checklist

| Item | Result |
|---|---|
| Complete history scanned for secrets with two tools | **Pass.** No secrets. One false alarm, explained in section 2 |
| Anything found is revoked and removed | Nothing to revoke |
| Demonstration data is synthetic | **Pass.** `orders` accepts only customer references that start with `SYNTHETIC-`. Orders come from a seeded generator. Tests use invented values |
| Personal details | **Pass.** Removed from every commit. See section 3 |
| Workflow logs and artifacts | No workflow has run. The first runs must be reviewed. Recorded test output was checked and contains no private values |
| Exported n8n workflows | None yet (Phase 4) |
| Commit author names and email addresses | **Pass.** Every commit shows the owner with a GitHub no-reply address. See section 4 |
| Licence | MIT, in this repository and in each folder under `repos/` |
| `.env`, keys, dumps and state files | **Pass.** Ignored, and never present in history |
| GitHub secret scanning and push protection | To be turned on as soon as a repository exists |

The scan covered every version of every file, all paths and all commit messages, on every branch and tag. Run it again with `python verification/publication/gate.py`. Both scanners were first tried on planted secrets, including deleted ones. Each missed one kind that the other found.

| Tool | Version | Finds |
|---|---|---|
| detect-secrets | 1.5.0 | Keywords and random-looking strings, plus known formats |
| secretlint | 13.1.0 | Known token formats |

gitleaks was the first choice for the second tool, but it could not be installed in the workspace.

## 2. The known false alarm

- **Where:** `docs/SYSTEM_ARCHITECTURE.md`, line 185. Rule: "Secret Keyword" in detect-secrets.
- **What:** the sentence that explains the policy keys. The rule looks for a word such as "secret" followed by a quoted value. It matched the name of the policy key `secrets_found` and took the following words as the value.
- **The "value" it reported:** ordinary text, beginning with `high_vulnerabilities` and ending with `accepts only required`.
- **Why it is safe:** the line contains only policy key names and allowed settings. There is no credential in it, and secretlint does not flag it.
- **How it is handled:** listed with its reason in `verification/publication/reviewed-findings.json`. An entry covers one rule, one file and one piece of text, so a real secret added to that file would still be reported.

There are no other findings.

## 3. Personal details

| Found by the check | Where | Status |
|---|---|---|
| The owner's first name and two private project names | A consistency script. It was meant to keep those names out of the documents | Removed from every commit. The script now looks for local user folders instead |
| Exact processor, Windows, WSL and tool versions, and a local folder path | Infrastructure document | Replaced by general values in every commit |
| Names of local folders | First version of the Phase 0 report | Replaced in every commit |

None of these was a credential.

Not found: email addresses, phone numbers, local addresses, the owner's surname, college or registration details.

After the rewrite, the owner's name appears as commit author, and the public account name `Soham-o` appears in workflow references. Both are intended.

## 4. Commit history rewrite

Done on 2026-12-30 with the owner's approval, before anything was published. It covered every commit on `main`, `phase-0-owner-review` and `phase-1-demo-apps`, and the tag `phase-0-initial`.

- **Author and committer** are now the owner on every commit. Dates and messages did not change.
- **The details in section 3** were removed from every version of every file. A made-up test address was also replaced by plain text, so that the scan has no other finding.
- **One commit disappeared.** It only corrected the folder path that was removed.
- **All commit IDs changed.** No document quotes one.
- Signatures made with the assistant's key were dropped. Commits are unsigned.

## 5. Base image for the first CI build

| Item | Value |
|---|---|
| Reference | `python:3.12.16-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76` |
| Contents | Python 3.12.16 on Debian 13 "trixie", slim |
| Kind | Multi-platform index. GitHub's runners use its `linux/amd64` image, `sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd` |

**Confirmed by two sources on 2026-12-30:** the [Docker Hub page](https://hub.docker.com/layers/library/python/3.12-slim), and Docker's own [repo-info records](https://github.com/docker-library/repo-info/blob/master/repos/python/remote/3.12.16-slim-trixie.md), read directly with Git. Both Dockerfiles use exactly this reference.

**Built on 2026-12-30** by the first CI runs, from exactly this digest.

**Vulnerabilities:** none rated critical, 53 high without a fix, and 42 without any rating. See [PHASE_1_REPORT.md](PHASE_1_REPORT.md), section 3. The policy `critical_vulnerabilities: block` stays.

## 6. After publication

Each published repository started with one clean commit, checked by the same gate before the push. The logs of the first runs were checked for credentials and personal details; none were found. Publishing `opsee` needs separate approval and a new run of this gate.

## 7. `opsee` itself, 2026-12-31

| Item | Result |
|---|---|
| Every version of every file and all commit messages, both scanners | 0 open findings; the one known false alarm from section 2 |
| Author and committer of every commit | The owner's no-reply address |
| `.env`, `secrets/`, `config/setup.yaml` | Ignored, never in the history |
| Personal e-mail addresses in any version of any file | None |

The owner accepted Phases 3 to 8 and published `opsee` on 2026-12-31. Read back from GitHub afterwards:

| Item | Result |
|---|---|
| Pushed | Only `main`, at `fffc89d`. No other branch, no tag |
| [First CI run](https://github.com/Soham-o/opsee/actions/runs/52907156621) | `Control plane` and `Container image` pass |
| Ruleset 30955726, "Protect main" | Pull request with 0 approvals; both checks required, from GitHub Actions only; no deletion, no force push; nobody may bypass it. A branch need not be up to date before merging, as in the other repositories |
| Secret scanning and push protection | On |

This ruleset was made by hand. The OpenTofu code describes the other four repositories, not this one.
