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

Never put a key into a chat, a ticket or Git. The folder `secrets/` is ignored by Git. The commands are for PowerShell, in the folder `opsee`. First: `New-Item -ItemType Directory -Force secrets`.

### 2.1 The repository `opsee-gitops`

1. Open <https://github.com/new>. Owner: your account. Name: `opsee-gitops`. **Public.**
2. Leave README, `.gitignore` and licence **off**. The prepared content in `repos/opsee-gitops` brings its own.
3. **Create repository.**
4. Push the prepared content to `main`. Do this before protecting `main`.
5. After 2.4, protect `main` like the others. The required check is `Charts and values`. The bypass list holds **only** the App `opsee-deployer`, because OP.see writes the released digest directly to `main`. People have no bypass.

### 2.2 The OAuth App for sign-in

1. Open <https://github.com/settings/applications/new>.
2. Name: `OP.see (local)`. Homepage: `http://localhost:8080`. Callback: `http://localhost:8080/api/v1/auth/callback`. Leave device flow off.
3. **Register application.** Put the client ID into `.env`: `Add-Content .env "OPSEE_OAUTH_CLIENT_ID=<client ID>"`.
4. **Generate a new client secret**, copy it, then: `Get-Clipboard | Set-Content -NoNewline secrets\oauth_client`. Empty the clipboard: `Set-Clipboard " "`.

### 2.3 The GitHub App `opsee-reader`

1. Open <https://github.com/settings/apps/new>. App names are unique on all of GitHub. If `opsee-reader` is taken, add your login; OP.see uses only the App ID.
2. Homepage: `http://localhost:8080`. **Webhook: untick "Active".** OP.see looks at GitHub every two minutes and finds everything by itself.
3. Repository permissions, all **Read-only**: Actions, Checks, Contents, Pull requests. Metadata is added by itself. Nothing else.
4. "Where can this app be installed?": **Only on this account.** **Create GitHub App.**
5. Put the App ID (not the client ID) into `.env`: `Add-Content .env "OPSEE_READER_APP_ID=<App ID>"`.
6. **Generate a private key.** Move the downloaded file: `Move-Item "$HOME\Downloads\<file>.private-key.pem" secrets\reader_app.pem`.
7. **Install App**, your account, **Only select repositories**: `opsee-demo-payments` and `opsee-demo-orders`.

### 2.4 The GitHub App `opsee-deployer`

As 2.3, with these differences:

- Name `opsee-deployer`. Repository permission: **Contents: Read and write.** Nothing else.
- `.env`: `OPSEE_DEPLOYER_APP_ID`. Key: `secrets\deployer_app.pem`.
- Install it **only** on `opsee-gitops`.

### 2.5 Check

`git status --short` must show nothing from `secrets` or `.env`. `git check-ignore .env secrets/oauth_client secrets/reader_app.pem secrets/deployer_app.pem` must print all four names. `docker compose up -d` applies the new values.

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

### 4.1 The Telegram bot (free)

1. In Telegram, open the verified account **@BotFather** and send `/newbot`. Choose a name, for example `OP.see alerts`, and a user name that ends in `bot`.
2. Copy the token, then: `Get-Clipboard | Set-Content -NoNewline secrets\telegram_bot`. Empty the clipboard: `Set-Clipboard " "`. Whoever has the token controls the bot. BotFather's `/revoke` replaces it.
3. Open your new bot and send it `/start`. A bot cannot write to you first.
4. Read the number of your chat with the method `getUpdates` of Telegram's Bot API (`result.message.chat.id`) and save it as `secrets\telegram_chat`. Read the token from its file, so that it never appears on the screen or in the command history.

### 4.2 Connect it to n8n

This needs OP.see running (part 1).

1. As administrator, create a machine token with the scopes `approvals:read` and `notifications:receipt` (`POST /api/v1/tokens`).
2. `make automation`, open `http://localhost:5678` once to create the n8n owner.
3. Run `automation/n8n/setup.py` with the variables named at its top. **Known gap:** it needs Python and the `n8n` command in one place with the `/data` volume. The n8n container has no Python, so this step does not work from Compose yet. It was tested with n8n installed directly.
4. Set `OPSEE_N8N_URL=http://n8n:5678` in `.env`, then `docker compose restart n8n worker`.

## 5. One person alone

The standard policy refuses self-approval. For a demonstration, set `OPSEE_DEMO_MODE=true` and use `policy: demonstration@1`. Every such approval is marked as self-approval on the page, in the audit trail and in the export.
