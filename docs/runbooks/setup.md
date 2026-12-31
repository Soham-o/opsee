# Runbook: first setup

Needs Docker, about 6 GB of free memory for everything, `make`, `k3d`, `kubectl`, `helm` and the `argocd` command line tool (v3.6.6, the version of the server). About 30 minutes; this estimate has not been tested by another person.

## 1. OP.see alone

```bash
make secrets      # random values in ./secrets
make up           # database, API, worker
make admin        # you become platform administrator
cp config/setup.example.yaml config/setup.yaml
```

In `config/setup.yaml`, replace `COMMIT_THAT_CALLERS_PIN` with the commit in the `uses:` line of `opsee-demo-orders/.github/workflows/ci.yml`. Then `make setup`.

## 2. GitHub (only the owner can do this)

| What | Settings |
|---|---|
| OAuth App for sign-in | Callback `http://localhost:8080/api/v1/auth/callback`. Client ID into `.env` as `OPSEE_OAUTH_CLIENT_ID`; the client secret into `secrets/oauth_client` |
| GitHub App `opsee-reader` | Read: actions, checks, contents, metadata, pull requests. Install on `opsee-demo-payments` and `opsee-demo-orders`. App ID as `OPSEE_READER_APP_ID`; private key into `secrets/reader_app.pem` |
| GitHub App `opsee-deployer` | Read and write: contents. Install **only** on `opsee-gitops`. App ID as `OPSEE_DEPLOYER_APP_ID`; private key into `secrets/deployer_app.pem` |

Webhooks stay off at first. OP.see looks at GitHub every two minutes and finds everything by itself.

`docker compose up -d` applies the new values. Never put a key into a chat, a ticket or Git.

## 3. The cluster

```bash
git clone https://github.com/Soham-o/opsee-gitops ~/opsee-gitops
make cluster GITOPS=~/opsee-gitops
argocd login localhost:30080 --plaintext --username admin      # password: argocd admin initial-password -n argocd
argocd account generate-token --account opsee > secrets/argocd_access
make traffic                                                    # in a second window
```

Keep `opsee-gitops` in a folder of its own, outside `opsee` and outside every other Git repository.

Set `OPSEE_PROMETHEUS_URL=http://host.docker.internal:30090` in `.env` and run `docker compose up -d`.

## 4. Messages (optional)

1. In Telegram, create a bot with BotFather and write it one message.
2. As administrator, create a machine token with the scopes `approvals:read` and `notifications:receipt` (`POST /api/v1/tokens`).
3. `make automation`, open `http://localhost:5678` once to create the n8n owner.
4. Run `automation/n8n/setup.py` with the variables named at its top. It needs the `n8n` command and the same `/data` volume.
5. Set `OPSEE_N8N_URL=http://n8n:5678` in `.env`, then `docker compose restart n8n worker`.

## 5. One person alone

The standard policy refuses self-approval. For a demonstration, set `OPSEE_DEMO_MODE=true` and use `policy: demonstration@1`. Every such approval is marked as self-approval on the page, in the audit trail and in the export.
