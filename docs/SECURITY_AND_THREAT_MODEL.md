# OP.see: Security and Threat Model

Status: Phase 0, for review. Method: trust boundaries from [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md) section 8, with STRIDE categories.

## 1. What we protect

| Asset | Why it matters |
|---|---|
| Authority to change `prod-sim` | The main thing an attacker would want |
| Integrity of evidence and policy | False evidence makes every gate useless |
| `opsee-deployer` private key | Can change what runs in every environment |
| Audit trail | Proof of what happened |
| CI identity (`opsee-workflows`) | Can sign images that OP.see will accept |

## 2. Assumptions

- GitHub and Sigstore are trusted.
- The laptop's operating system and disk are trusted. BitLocker or device encryption should be on.
- All repositories are public, so everything in them, including workflow logs, is visible to anyone.
- The cluster is a local demonstration and is not reachable from the internet.

## 3. Threats

STRIDE: **S**poofing, **T**ampering, **R**epudiation, **I**nformation disclosure, **D**enial of service, **E**levation of privilege. Residual risk is what remains after the controls.

| ID | Threat | Type | Controls | Residual |
|---|---|---|---|---|
| T-1 | Forged webhook starts a release | S | HMAC on raw body; data is fetched from GitHub, not from the payload | Low |
| T-2 | Developer edits the pipeline to fake passing checks | T, E | Signer must be the trusted workflow; digest-bound attestations; independent scan | Medium: tests can be weak |
| T-3 | Third-party action or scanner is compromised | T, I | SHA and digest pinning, `permissions: {}`, short-lived tokens, no secrets in build jobs | Medium |
| T-4 | Malicious pull request runs code in CI | E | `pull_request_target` banned; forks get no secrets; approval needed for first-time contributors | Low |
| T-5 | n8n is compromised or misconfigured | E | Token is limited to reads and receipts; no decision endpoint; not exposed to the internet | Low |
| T-6 | Someone approves without the right | S, E | GitHub sign-in, role check on the server, numeric user ID, CSRF token | Low |
| T-7 | Approver approves one thing and another is deployed | T | Approval is tied to digest and evaluation; checked again before commit; running digest checked after | Low |
| T-8 | Author approves their own release | E | `allow_self_approval: false` by default; exceptions recorded | Medium while one person runs the project |
| T-9 | Direct edit of the GitOps repository | T | Ruleset limits writers; drift detector; Argo CD project limits | Medium: detected, not always prevented |
| T-10 | Policy is weakened to let a release through | T | Immutable versions; only administrators publish; administrators cannot approve unless given that role | Medium |
| T-11 | Old image with new vulnerabilities is promoted | T | Maximum scan age; evaluated again before each environment | Low |
| T-12 | Secrets leak through logs, reports or messages | I | Redaction filter, secret scan in CI, no reports in notifications | Medium |
| T-13 | Audit trail is edited to hide something | R, T | Append-only triggers, hash chain, head hash stored in Git | Low |
| T-14 | Stolen `opsee-deployer` key | E | Write access to one repository; drift detector reports commits OP.see did not make; key rotation steps | Medium |
| T-15 | Public tunnel exposes the API | I, D | Tunnel reaches only the webhook path; body limit; rate limit; off by default | Low |
| T-16 | Workload attacks the cluster or other environments | E | No host access, restricted pod security, network policies, separate service accounts | Medium: shared cluster |
| T-17 | Server-side request forgery through a health URL | I | Only administrators set it; restricted to an allowed host list; redirects are not followed | Low |
| T-18 | Malicious text in a commit message or log runs in the dashboard | T | React escaping, no raw HTML, strict content security policy | Low |
| T-19 | Crafted scan report or SBOM exhausts the worker | D | Size limits, streaming parse, timeouts, memory limit | Low |
| T-20 | AI advice is manipulated by text in logs | T | Policy engine cannot read AI output; advice is labelled; no tools or credentials given to the model | Low |

## 4. Authentication and authorisation

- **Users** sign in with GitHub. Only accounts added by an administrator are accepted. The numeric GitHub ID is the identity, because usernames can be changed and reused.
- **Sessions** last at most 8 hours, live on the server and can be revoked.
- **Decisions** need a session. A production decision also needs a sign-in less than 30 minutes old.
- **Every check runs in the API.** The dashboard hides buttons for convenience only.
- **Administrators are not approvers.** Holding both roles must be granted explicitly and is audited.

## 5. Credentials

| Credential | Permissions | Location | Lifetime |
|---|---|---|---|
| `opsee-reader` App key | Read: actions, attestations, contents, metadata, pull requests on app repositories | File mounted into the worker only | Rotate every 6 months |
| `opsee-deployer` App key | Read and write: contents on `opsee-gitops` only | File mounted into the worker only | Rotate every 6 months |
| GitHub OAuth client secret | Sign-in | API only | Rotate every 6 months |
| Webhook secrets, one per App | Verify GitHub | API only | Rotate every 6 months |
| Argo CD token | `applications, get` | Worker only | 90 days |
| n8n API token | Three read scopes and `notifications:receipt` | n8n credential store | 90 days |
| n8n event secret | Verify OP.see events | Worker and n8n | 90 days |
| n8n encryption key | Protects n8n's stored credentials | `.env`; back it up separately | Not rotated routinely |
| Database passwords | Separate owner and application roles | `.env` | On suspicion |
| CI | OIDC and `GITHUB_TOKEN`, per job | None stored | Minutes |

**Handling rules**

- `.env` and `secrets/` are in `.gitignore`. The repository contains `.env.example` with names and no values.
- Secrets are mounted as files where the software supports it, because environment variables are easier to leak.
- The API never receives the GitHub App keys, so a flaw in the public-facing process does not expose them.
- `make secrets-init` generates random values locally in Phase 3. Nothing has a default password.
- A pre-commit hook and CI both scan for secrets. If one leaks, **revoke it first**, then clean up. Removing it from Git history is not enough.

## 6. CI/CD security

| Rule | Reason |
|---|---|
| Workflow-level `permissions: {}`, with each job adding only what it needs | A compromised step gets very little |
| Actions pinned to a full commit SHA | Tags can be moved, as happened to `trivy-action` |
| Test and scan jobs are separate from the job that can push images and sign | Project code never runs with write permission |
| No `pull_request_target` and no untrusted values inside `run:` | Prevents script injection |
| Images are published only from the release branch | Pull requests cannot publish |
| Tags are for people; OP.see uses digests only | Tags can be overwritten |
| `main` needs a pull request and passing checks | Every change is recorded |
| `opsee-workflows` accepts changes from the maintainer only | It is the root of trust for evidence |

**Attestation checks.** All must pass: valid signature; signer workflow equals `services.trusted_workflow`; source repository and commit match the run; subject digest equals the artifact digest; the workflow ran on the release branch. Phase 2 confirms the exact `gh attestation verify` options and tests each failure case.

## 7. Webhook security

Covered in [API_SPECIFICATION.md](API_SPECIFICATION.md) section 5. The order matters: size limit, signature, then parsing. JSON from an unverified sender is never parsed.

## 8. Deployment permissions

- OP.see has **no write access to the cluster**. It writes Git and reads Argo CD.
- Each Argo CD project allows one source repository and one namespace, and no cluster-level resources.
- `ValidatingAdmissionPolicy` rejects images without a digest or from outside our GHCR path.
- Namespaces use the `restricted` pod security standard, resource quotas and default-deny network policies. k3s's built-in network policy support must be confirmed in Phase 5.
- **If verification and rollback both fail, automation stops.** Repeated automatic changes to a broken system make recovery harder.

## 9. Audit and logging

**Always audited:** sign-in and failed sign-in, role and token changes, service and policy changes, release creation, evidence results, policy verdicts, approval requests and decisions, denied decisions, GitOps commits, verification results, rollbacks, incidents and drift.

Each event records who, what, when, which item, and the correlation ID.

**Never logged:** tokens, cookies, authorisation headers, keys, webhook secrets, OAuth codes or full webhook bodies. A test sends marked fake secrets through every entry point and fails if any appears in the logs.

**Personal data.** OP.see stores GitHub IDs and usernames. Commit author emails are not copied into its tables. Webhook payloads, which can include them, are deleted after 30 days.

## 10. Security test plan

| Test | Threats | Phase |
|---|---|---|
| Image from an untrusted workflow, and a valid attestation for a different digest | T-2 | 2, 3 |
| Workflow linting (`zizmor`, `actionlint`) | T-3, T-4 | 1 |
| Bad, missing, replayed and oversized webhooks | T-1 | 3 |
| Every endpoint tested with every role and token | T-5, T-6 | 3 |
| Stale, expired and self approvals | T-7, T-8 | 3 |
| Audit edit, delete, truncate and rebuild | T-13 | 3 |
| Health URL pointing to internal addresses | T-17 | 5 |
| Image by tag or from another registry | T-9, T-16 | 5 |
| Manual GitOps commit | T-9, T-14 | 5 |
| Fake secrets searched for in logs | T-12 | 3, 8 |

## 11. Accepted risks

1. One person holds every role, so separation of duties is shown rather than achieved.
2. Environments share a cluster.
3. Someone with full control of the laptop controls everything.
4. OP.see detects a direct GitOps change after it happens. Argo CD may already have applied it.
