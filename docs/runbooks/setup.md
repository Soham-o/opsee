# Runbook: first setup

Needs Docker, about 6 GB of free memory for everything, `make`, `k3d`, `kubectl`, `helm` and the `argocd` command line tool (v3.6.6, the version of the server). About 30 minutes; this estimate has not been tested by another person. If you want to be that person: [clean-install-test.md](clean-install-test.md).

## 1. OP.see alone

```bash
make secrets      # random values in ./secrets
make up           # database, API, worker
make admin        # you become platform administrator
cp config/setup.example.yaml config/setup.yaml
```

In `config/setup.yaml`, replace `COMMIT_THAT_CALLERS_PIN` with the commit in the `uses:` line of `opsee-demo-orders/.github/workflows/ci.yml`. Then `make setup`.

Little memory, or keys that were never used? Follow [first-test.md](first-test.md) first.

## 2. GitHub (only the owner can do this)

Never put a key into a chat, a ticket or Git. Replace `<...>` completely, brackets included. The folder `secrets/` is ignored by Git. The commands are for PowerShell, in the folder `opsee`. First: `New-Item -ItemType Directory -Force secrets`.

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
make connect                                                    # a read-only Argo CD token, and one network for both
make preflight                                                  # asks every live connection once; changes nothing
make traffic                                                    # in a second window
```

Keep `opsee-gitops` in a folder of its own, outside `opsee` and outside every other Git repository.

`make tools` installs the pinned `k3d`, `kubectl` and `argocd` on 64-bit Linux and WSL. `make connect` also writes `COMPOSE_FILE=` into `.env`; remove that line after you delete the cluster, because its network is gone then.

The first deployment, a crash on purpose and the way back: [live-deployment.md](live-deployment.md).

Only now set `auto_promote: true` for `dev` in `config/setup.yaml`, if new eligible versions should go there by themselves, and run `make setup` again. Without a cluster, OP.see would write to `opsee-gitops` and then wait in vain.

## 4. Messages (optional)

### 4.1 The Telegram bot (free)

1. In Telegram, open the verified account **@BotFather** and send `/newbot`. Choose a name, for example `OP.see alerts`, and a user name that ends in `bot`.
2. Copy the token, then: `Get-Clipboard | Set-Content -NoNewline secrets\telegram_bot`. Empty the clipboard: `Set-Clipboard " "`. Whoever has the token controls the bot. BotFather's `/revoke` replaces it.
3. Open your new bot and send it `/start`. A bot cannot write to you first.
4. Read the number of your chat with the method `getUpdates` of Telegram's Bot API (`result.message.chat.id`) and save it as `secrets\telegram_chat`. Read the token from its file, so that it never appears on the screen or in the command history.

### 4.2 Connect it to n8n

This needs OP.see running (part 1) and the two files from 4.1. Nothing else has to be installed.

1. `make messages`. It makes a new token for n8n (90 days; the old one stops working), puts the workflows and their credentials into n8n, and starts it. Run it again after changing the bot, or before the token ends.
2. Open `http://localhost:5678` once and create the n8n owner, so that nobody else on this computer can.
3. Put `OPSEE_N8N_URL=http://n8n:5678` into `.env`, then `docker compose up -d`. A plain `restart` would not read the new value.

## 5. One person alone

The standard policy refuses self-approval. For a demonstration, set `OPSEE_DEMO_MODE=true` and use `policy: demonstration@1`. Every such approval is marked as self-approval on the page, in the audit trail and in the export.
