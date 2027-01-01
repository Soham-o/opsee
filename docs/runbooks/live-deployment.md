# Runbook: the first live deployment

Goal: one approved version goes through OP.see, `opsee-gitops` and Argo CD into a running cluster, a second one is crashed on purpose, and OP.see goes back by itself.

**Status: not done yet with real keys.** The job "Setup rehearsal" in [integration.yml](../../.github/workflows/integration.yml) runs the setup on a fresh machine, and the cluster tests run the same crash against a stand-in for GitHub. What only this runbook shows: the write by the real `opsee-deployer`, a message through n8n to the real Telegram, and both together.

- Time: about 90 minutes. Do it in one sitting: `opsee-gitops` is public, and its last commits stay.
- **Use it before 2027-01-07.** The first look at GitHub goes back seven days, and this needs the two signed `payments` builds from 2026-12-31. Later: merge a small change in `opsee-demo-payments` twice first, which publishes two new signed images.
- Use `payments` only. `orders` can stay empty.
- All commands run in the folder `opsee`, in Ubuntu (WSL) or in a Codespace.

**Before you start:** the pull request "Let OP.see measure health" in `opsee-gitops` must be merged. Without it, the network rules refuse OP.see's health check and every deployment fails. `grep -c ipBlock ~/opsee-gitops/charts/service/templates/all.yaml` must print `1` after part 4 has cloned the repository.

## 1. Choose the machine

| | A: Codespace, 4 cores and 16 GB | B: this computer, two stages |
|---|---|---|
| Everything at once | yes | no: Telegram first, then the cluster |
| Your private keys | are copied to a virtual machine of GitHub, and deleted with it | stay here |
| Free memory needed | none here | about 4 GB for stage 1, 5 GB for stage 2 |
| Cost | 4 core hours for every hour, from your free monthly hours; check [your usage](https://github.com/settings/billing) first | none |
| Tried | not yet; the same commands run on a GitHub Actions machine | not yet |

### A: Codespace

On your computer, in the folder `opsee`, with the `gh` command line tool:

```bash
gh auth refresh -h github.com -s codespace
gh codespace create -R Soham-o/opsee -b main -m standardLinux32gb --idle-timeout 60m
gh codespace list                                   # copy the name
CS=<name>
gh codespace cp -c $CS .env secrets/oauth_client secrets/reader_app.pem secrets/deployer_app.pem secrets/telegram_bot secrets/telegram_chat 'remote:/workspaces/opsee/'
gh codespace ports forward 8080:8080 5678:5678 3000:3000 30080:30080 -c $CS     # leave this window open
```

The forwarding matters: the sign-in returns to `localhost:8080`. Stop a local OP.see first (`make down`), because it uses the same ports. Then, in a second window:

```bash
gh codespace ssh -c $CS        # or open the Codespace in the browser and use its terminal
cd /workspaces/opsee && mkdir -p secrets && chmod 700 secrets
mv oauth_client reader_app.pem deployer_app.pem telegram_bot telegram_chat secrets/
git status --short             # must print nothing
```

### B: this computer

Do parts 2 and 3 with n8n. Then stop n8n, and do the rest:

```bash
docker compose --profile automation stop n8n
sed -i 's/^OPSEE_N8N_URL=.*/OPSEE_N8N_URL=/' .env && docker compose up -d
```

Without this, messages of stage 2 are tried for about ten minutes and then given up. Close the browser tabs and programs that you do not need. If memory ends, the cluster is what fails first; use a Codespace then.

## 2. OP.see

```bash
make tools && export PATH="$HOME/.local/bin:$PATH"
make up && make admin
PIN=$(grep -ohE 'release-build.yml@[0-9a-f]{40}' repos/opsee-demo-payments/.github/workflows/ci.yml | cut -d@ -f2)
sed "s/COMMIT_THAT_CALLERS_PIN/$PIN/; /prod-sim:/s/standard@1/demonstration@1/" config/setup.example.yaml > config/setup.yaml
grep -q '^OPSEE_DEMO_MODE=' .env || echo 'OPSEE_DEMO_MODE=true' >> .env
make setup && docker compose up -d --wait
```

`demonstration@1` is used for `prod-sim` only, and allows you to approve your own deployment. **That is a self-approval, and it is marked as one everywhere. It is not separation of duties.** With a second person, leave `standard@1` and give them the role `release_manager` instead.

Sign in at <http://localhost:8080>. After about five to ten minutes `payments` shows two **eligible** releases: `584ba04` (old) and `90fb0fa` (new).

## 3. Telegram through n8n

```bash
make messages
grep -q '^OPSEE_N8N_URL=' .env && sed -i 's|^OPSEE_N8N_URL=.*|OPSEE_N8N_URL=http://n8n:5678|' .env || echo 'OPSEE_N8N_URL=http://n8n:5678' >> .env
docker compose up -d --wait
```

Open <http://localhost:5678> and create the owner. Then open a **blocked** release and press **Collect evidence again**. A message "Blocked: …" arrives in Telegram.

📷 **1** the message in Telegram · **2** the run in n8n under "Executions" (no credentials in the picture)

## 4. The cluster

```bash
git clone https://github.com/Soham-o/opsee-gitops ~/opsee-gitops
make cluster GITOPS=~/opsee-gitops
make connect
make preflight
```

Go on only when the last line is `ready`. In variant B the line for n8n says `skip`. Start the traffic in a **second window** and leave it running; without it, OP.see cannot measure health and lets the deployment fail:

```bash
make traffic
```

## 5. The old version goes live

In the dashboard, release `584ba04` of `payments`: **Deploy** to `dev`, then `staging`, then `prod-sim`. Wait for **succeeded** each time, about two to four minutes. `prod-sim` asks for your approval first. This version is the one that OP.see goes back to later.

Then check that Git, Argo CD and the running pod say the same:

```bash
tools/show_running.sh payments prod-sim
```

📷 **3** the finished release with its approval marked as self-approval · **4** the commit by `opsee-deployer` at <https://github.com/Soham-o/opsee-gitops/commits/main> · **5** the output of the command · **6** the application in Argo CD (<http://localhost:30080>, "Synced" and "Healthy")

## 6. The new version, and the crash

Deploy `90fb0fa` to `dev` and `staging` in the same way. Request `prod-sim`, but **do not approve yet**. First, in a **third window**:

```bash
make crash SERVICE=payments PLACE=prod-sim | tee ~/crash.txt
```

Now approve. The script waits until the new version is running and ready, and then deletes its pods again and again. OP.see measures health for a minute after the change, sees the failure, marks the deployment **failed**, opens an incident and writes the old version into Git. The script ends by itself with "The old version … runs again".

The crash is made from outside, on purpose. The image is fine, and the release stays as it is.

```bash
tools/show_running.sh payments prod-sim      # the old digest again
make audit                                   # the audit chain is intact
```

📷 **7** the failed deployment with its reason and the rollback below it · **8** the incident · **9** the two new commits in `opsee-gitops` · **10** the Telegram messages (variant A) · **11** `~/crash.txt` and the last two outputs

## 7. Grafana with real numbers

Leave everything running for ten more minutes, then:

```bash
make monitoring
```

Open <http://localhost:3000> (user `admin`, password in `secrets/grafana_admin`), page "Control plane", last hour.

📷 **12** the whole page, 1600 pixels wide, saved as `docs/images/grafana/control-plane.png`. It replaces the picture with sample numbers; the captions in `README.md` and `docs/PHASE_6_REPORT.md` must change in the same pull request.

## 8. Keep the evidence, then clean up

```bash
mkdir -p ~/evidence && cp ~/crash.txt ~/evidence/
docker compose logs --no-color worker > ~/evidence/worker.txt
git -C ~/opsee-gitops pull -q && git -C ~/opsee-gitops log -6 --format='%h %an %ad %s' > ~/evidence/gitops.txt
docker stats --no-stream > ~/evidence/usage.txt
make backup && mv backups/*.dump ~/evidence/
```

Look through the files and pictures before you publish any. The backup is private: it holds your sign-in name. In a Codespace, fetch them first (`gh codespace cp -r -c $CS 'remote:evidence' .`), then delete the machine and the keys with it: `gh codespace delete -c $CS`.

Cluster away, OP.see stopped: `k3d cluster delete opsee`, remove the line `COMPOSE_FILE=` from `.env`, `make down`.

`opsee-gitops` now names versions that run nowhere. That is fine: the next `make cluster` starts exactly these.

## If something stops

| What you see | Do |
|---|---|
| `make preflight` says `FAIL Argo CD` | Run `make connect` again; it makes a new token |
| `FAIL Prometheus` | Wait 30 seconds and try again |
| Deployment stays "syncing" and fails after ten minutes | `kubectl --context k3d-opsee get events -n prod-sim --sort-by=.lastTimestamp`, and look at the application in Argo CD |
| Deployment fails, health "unknown" | `make traffic` was not running. Start it and deploy again |
| The approval button is refused | `OPSEE_DEMO_MODE=true` is missing in `.env`, or `prod-sim` still has `standard@1`. Repeat part 2 |
| `make crash` ends with "did not go back" | Take the worker's log as evidence. OP.see did not do its job, and that is a result too |
