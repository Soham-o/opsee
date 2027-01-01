# Runbook: first test with your own keys

Four steps, each needs more memory than the one before. Stop where the memory ends; every step is useful alone. Nothing here deploys anything or writes to `opsee-gitops`. Run the commands in Ubuntu (WSL), in the folder `opsee`.

## 1. The GitHub keys, without Docker (about 20 MB, one minute)

```bash
python3 tools/check_keys.py
```

It asks GitHub whether the App IDs and keys belong together, whether each App has exactly the planned permissions and reaches only the planned repositories, and whether client ID and secret of the sign-in are right. It changes nothing and prints no key. The last line must be `everything is right`.

## 2. OP.see alone

Close what you do not need first; about 4 GB of free memory is comfortable. The first start builds the image and takes several minutes. The first scan also downloads a database of about 1.9 GB.

```bash
make up && make admin
sed 's/COMMIT_THAT_CALLERS_PIN/<pinned commit>/' config/setup.example.yaml > config/setup.yaml
make setup
```

The example has `auto_promote: false` everywhere. Leave it so until a cluster runs: with `true`, OP.see writes the new digest to the public `opsee-gitops` and then waits for an Argo CD that is not there.

If the build stops while downloading, see [operations.md](operations.md).

| Look | It proves |
|---|---|
| Sign in at <http://localhost:8080> | The OAuth App works, and you are administrator |
| Within about five minutes both services show releases | `opsee-reader` works |
| Builds with a signature from the pinned commit are **eligible**; the two unsigned builds from Phase 1 are **blocked** | Signatures, scan and policy work with real data |
| No open incident | OP.see could read `opsee-gitops` with `opsee-deployer` |

The first look at GitHub goes back seven days. Older builds do not appear.

**Not tested here:** a write by `opsee-deployer`. That is part of the [first live deployment](live-deployment.md), with a cluster.

## 3. Telegram through n8n

Start this after the scans of step 2 are done: the scanner is what needs most memory, and it then rests until 03:17 UTC.

```bash
make messages
echo 'OPSEE_N8N_URL=http://n8n:5678' >> .env
docker compose up -d
```

Open <http://localhost:5678> and create the owner. Then open a **blocked** release in OP.see and press **Collect evidence again**. It is blocked again, and a message "Blocked: …" arrives in Telegram.

## 4. Stop

`make down`. The data stays. The cluster is a separate step ([setup.md](setup.md), part 3).
