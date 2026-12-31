# Runbook: when something is wrong

| Situation | Do this |
|---|---|
| **"Rollback blocked" incident** | The faulty version is still running on purpose. Read the reason on the incident page. A release manager records *fix forward* or *leave as it is*. Then release the fix. There is no switch that overrides the gate |
| **"Rollback failed" incident** | OP.see tries nothing else. Look at Argo CD (`http://localhost:30080`) and the pod's log. After the repair, close the incident with an explanation |
| **"Unmanaged change" incident** | Somebody changed `opsee-gitops` by hand. `git log -- apps/` shows who. Undo it with a pull request, or release the version properly |
| **A deployment stays at "verifying"** | Usually too little traffic. Start `make traffic`. It fails by itself at its deadline |
| **A release stays at "collecting evidence"** | An outside system does not answer. After five tries the release says which one. Then *Collect evidence again* |
| **No new releases** | `docker compose logs worker`. Check that the build ran on `main` through the trusted workflow |
| **A workflow commit was bad** | `POST /api/v1/trusted-workflows/{sha}/revoke`. The answer lists the releases that used it |
| **The image build stops at `wget` with "Connection refused"** | Your network cannot reach one of GitHub's download addresses, and `wget` in the image tries only one. Build once with an address that works, then start without building again: `docker build --add-host release-assets.githubusercontent.com:185.199.108.133 -t opsee:local .` and `docker compose up -d --wait` (not `make up`). The files are still checked against their stored checksums. The address was right on 2026-12-31 and can change |
| **A person leaves** | `PUT /api/v1/teams/{team}/members/{github_id}` with `"is_active": false`. Their sessions end at once |
| **A key may be stolen** | Delete it at its source first (GitHub App, Argo CD, Telegram), put the new one into `secrets/`, then `docker compose up -d --force-recreate worker`. After a stolen `opsee-deployer` key, compare `git log` of `opsee-gitops` with OP.see's deployments |
| **The audit check reports a broken entry** | Stop, copy the database, and tell the owner. Compare with the hashes in the commits of `opsee-gitops` (`Opsee-Audit-Head`). Do not repair it |

**Follow one release:** its correlation ID is on every log line (`docker compose logs worker | grep ID`), and without the dashes it is the trace ID in Jaeger (`http://localhost:16686`).
