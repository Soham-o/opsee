# Runbook: can somebody else install this?

For a person who has **not** worked on OP.see. The goal is 30 minutes. Follow only what is written; where you have to guess, that is a finding. The owner may watch, but not help.

**What you need:** a computer with Docker, `git`, `make`, Python 3 and 4 GB of free memory, and a GitHub account of your own. On Windows, work in Ubuntu (WSL), in your home folder.

**What you will not see:** releases. OP.see finds them with an App that only the owner can install. The test ends with an empty dashboard that you are signed in to.

## Before

```bash
mkdir -p ~/opsee-test && cd ~/opsee-test
{ date; uname -sr; nproc; free -h; df -h .; docker version --format '{{.Server.Version}}'; } | tee before.txt
```

## Clock 1: GitHub account work

Start a stopwatch. Do [setup.md](setup.md), part 2.2 only: create an OAuth App and note its client ID and secret. **Stop it.** If you also want Telegram, time part 4.1 separately.

## Clock 2: download, build, start

```bash
start=$(date +%s)
git clone https://github.com/Soham-o/opsee.git && cd opsee
echo "OPSEE_OAUTH_CLIENT_ID=<client ID>" > .env
make secrets
read -rs value && printf %s "$value" > secrets/oauth_client && unset value     # paste the client secret, then Enter; nothing is shown
time make up
make admin GITHUB_ID=<your number> GITHUB_LOGIN=<your login>     # the number: https://api.github.com/users/<your login>, field "id"
echo "build and start: $(( $(date +%s) - start )) s" | tee ../times.txt
```

Open <http://localhost:8080> and sign in. **You are done when you see the empty release list with your name.**

## Measure, one minute after signing in

```bash
{ docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}'; docker system df; df -h .; free -h; } | tee ../after.txt
docker compose ps
```

CPU is a moment, so run the first command three times. `docker stats` does not include Docker itself; the difference of `free -h` before and after does.

## Report

| | |
|---|---|
| Date, system, memory, processor cores | |
| Clock 1, GitHub account | min |
| Clock 2, download, build, start | min |
| Time lost by looking for something | min |
| Memory of all containers; of the computer before and after | |
| Highest CPU seen | |
| Disk used (`docker system df`, `df -h`) | |
| Steps that were unclear, missing or wrong | |
| Finished without help? | yes / no |

Send the table with `before.txt`, `after.txt` and `times.txt`. They hold no secret; do not send `.env` or `secrets/`.

## Clean up

```bash
docker compose down --volumes && docker image rm opsee:local && cd ~ && rm -r ~/opsee-test
```

Then delete the OAuth App at <https://github.com/settings/developers>.
