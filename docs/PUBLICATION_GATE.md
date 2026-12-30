# OP.see: Publication Gate

Date: 2026-12-30. Status: **checks done; three owner decisions open.** Nothing has been created on GitHub or pushed.

## 1. Checklist

| Item | Result |
|---|---|
| Complete history scanned for secrets with two tools | **Pass.** No secrets. One false alarm, explained in section 2 |
| Anything found is revoked and removed | Nothing to revoke |
| Demonstration data is synthetic | **Pass.** `orders` accepts only customer references that start with `SYNTHETIC-`. Orders come from a seeded generator. Tests use invented values |
| Personal details | **Open.** See section 3 |
| Workflow logs and artifacts | No workflow has run. The first runs must be reviewed. Recorded test output was checked and contains no private values |
| Exported n8n workflows | None yet (Phase 4) |
| Commit author names and email addresses | **Open.** Every commit shows "Claude". See section 4 |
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

The only other reviewed finding is a made-up address at `example.com`, a domain reserved for examples. A test uses it to prove that unexpected fields are refused.

## 3. Personal details

| Found | Where | Status |
|---|---|---|
| The owner's first name and two private project names | A consistency script. It was meant to keep those names out of the documents | Removed from current files. **Still in history** |
| Exact processor, Windows, WSL and tool versions, and a local folder path | Infrastructure document | Replaced by general values. **Still in history** |
| Names of local folders | First version of the Phase 0 report | Changed since. **Still in history** |

None of these is a credential. They are still better removed before publication, because a public history cannot be taken back.

Not found: email addresses, phone numbers, local addresses, the owner's surname, college or registration details.

After the rewrite, the owner's name appears as commit author, and the public account name `Soham-o` appears in workflow references. Both are intended.

## 4. Commit history rewrite

**Scope.** Every commit has "Claude" as author and committer. All branches start from the first commit, so all of them change: `main`, `phase-0-owner-review`, `phase-1-demo-apps` and the tag `phase-0-initial`. Every commit ID changes. No document quotes a commit ID.

Two options were rehearsed on disposable clones:

| | A: author only | B: author, and remove the details in section 3 |
|---|---|---|
| Author, committer | Changed on every commit | Changed on every commit |
| File contents | Identical in every commit | Only the listed details change |
| Dates and messages | Unchanged | Unchanged |
| Number of commits | Unchanged | One fewer: a commit that only corrected the removed folder path becomes empty |
| Section 3 details | **Stay in public history** | Gone from every commit |
| Checks after the rewrite | Files are identical | Phase 0 first report 16/7/36 and all current checks still pass |

**Recommendation: B.** The rewrite also drops the signatures made with the assistant's key. New commits are unsigned unless the owner adds a signing key.

A backup of the original history is kept outside the repository until the owner confirms the result.

## 5. Base image for the first CI build

| Item | Value |
|---|---|
| Reference | `python:3.12.16-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76` |
| Contents | Python 3.12.16 on Debian 13 "trixie", slim |
| Kind | Multi-platform index. GitHub's runners use its `linux/amd64` image, `sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd` |

**Confirmed by two sources on 2026-12-30:** the [Docker Hub page](https://hub.docker.com/layers/library/python/3.12-slim), and Docker's own [repo-info records](https://github.com/docker-library/repo-info/blob/master/repos/python/remote/3.12.16-slim-trixie.md), read directly with Git. Both Dockerfiles use exactly this reference.

**Not done:** the image has not been pulled or built on. The first CI run does that.

**Watch in Phase 2.** Docker Hub lists known vulnerabilities for this image. Their severity could not be read reliably. If any is critical, the policy `critical_vulnerabilities: block` will block every release until a fixed base image is available. Check this at the start of Phase 2.

## 6. Open decisions

1. **History rewrite:** option A or B, and confirmation of the email address.
2. **Licence.** There is no licence file. Without one, others may view the code but have no permission to use it. MIT or Apache-2.0 are the usual choices for a portfolio.
3. **Creating repositories.** Phase 1 needs three: `opsee-workflows`, `opsee-demo-payments` and `opsee-demo-orders`. `opsee` can follow, and `opsee-gitops` is not needed before Phase 5.
