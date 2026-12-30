# OP.see: Infrastructure and Hosting

Status: Phase 0, revised after owner review. **All pricing and limits checked on 2026-12-30.** Free plans change often, so check again before signing up for anything.

Evidence labels: **[O]** official documentation or pricing page. **[3P]** third-party page, less reliable. **[?]** not confirmed.

## 1. Recommendation

**Primary: local-first.** OP.see, n8n, monitoring and Kubernetes run on the laptop. GitHub provides CI, image storage and attestations. No payment card is needed, and nothing expires.

**Fallback: small hosted control plane.** The API runs on Render, PostgreSQL on Neon, and the dashboard on Cloudflare. Kubernetes runs in GitHub Codespaces. Use this if the laptop cannot cope or a public link is needed.

The main reason for local-first is that **no card-free option found here runs the whole system continuously**. The free hosts sleep, exclude background workers, or have a monthly credit too small for eight services.

## 2. Comparison

| Environment | Purpose | Free option | Credit card required? | Limitations |
|---|---|---|---|---|
| Development | Write and run code | WSL2, VS Code, Docker | No | 16 GB RAM shared with Windows |
| CI/CD | Test, build, scan, attest | GitHub Actions, public repositories | No | Workflow logs are public |
| Backend hosting | API and worker | Local Compose; fallback Render Free | No (local); not stated by Render [?] | Render sleeps after 15 minutes and has no free workers |
| Database | State, audit, queue | Local PostgreSQL; fallback Neon Free | No | Neon: 1 GB and 100 CU-hours per project |
| Queue | Background jobs | PostgreSQL (Procrastinate) | No | None extra; no Redis needed |
| Frontend hosting | Dashboard | Local; fallback Cloudflare static assets | Not stated in the pages checked [?] | 20,000 files per version |
| n8n hosting | Notifications | Self-hosted Community edition | No | Must be running to send messages |
| Container registry | Images by digest | GitHub Container Registry | No | "Currently free", with a month's notice of changes |
| Kubernetes | Deployment demonstration | k3d locally; fallback Codespaces | No | One node |
| Monitoring | Metrics and dashboards | Prometheus and Grafana locally | No | Short retention |

## 3. Findings

### 3.1 Development

| Option | Finding | Verdict |
|---|---|---|
| Docker Desktop on WSL2 | Free for personal use and education [O: [licence](https://docs.docker.com/subscription/desktop-license.md)]. Needs 8 GB RAM and a recent WSL [O: [install guide](https://docs.docker.com/desktop/setup/install/windows-install.md)] | **Selected** |
| Docker Engine inside WSL2 | Avoids Docker Desktop's own memory use; more manual setup | Alternative if memory is short |
| GitHub Codespaces | 120 core-hours and 15 GB-month free, no payment details needed; blocked at the limit [O: [billing](https://docs.github.com/en/enterprise-cloud@latest/billing/concepts/product-billing/github-codespaces), [overview](https://docs.github.com/en/codespaces/about-codespaces/what-are-codespaces)] | **Fallback** |

120 core-hours is 60 hours a month on a 2-core machine. That suits demonstrations and emergencies, not daily work. Local development is sufficient.

### 3.2 CI/CD

| Fact | Source |
|---|---|
| Standard runners are free for public repositories | [O: [Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions)] |
| Private repositories get $12 of compute a month, about 2,000 Linux minutes at $0.006. Usage stops at the limit if there is no payment method | [O: same page]. Some GitHub pages still say 2,000 minutes |
| Larger runners always cost money | [O: same page] |
| Artifact storage is 500 MB, shared with Packages | [O: same page] |
| 20 jobs can run at once | [O: [limits](https://docs.github.com/en/actions/reference/usage-limits-billing-and-administration)] |
| Attestations work on the free plan for public repositories only | [O: [attestations](https://docs.github.com/actions/security-guides/using-artifact-attestations-to-establish-provenance-for-builds)] |
| Deployment protection rules on the free plan are for public repositories only | [O: [plans](https://docs.github.com/en/get-started/learning-about-github/githubs-plans)] |
| Container registry storage and bandwidth are currently free; one month's notice of any change | [O: [Packages billing](https://docs.github.com/en/billing/concepts/product-billing/github-packages)] |

**Effect on the project:** repositories must be public. The owner accepts this, subject to the publication gate in the [security document](SECURITY_AND_THREAT_MODEL.md) and separate approval to create them. Keep CI artifacts for 7 days to stay under 500 MB. Use only standard `ubuntu` runners.

### 3.3 Application hosting

| Service | What is free | Card? | Problem for OP.see | Verdict |
|---|---|---|---|---|
| **Render** | Web services, 750 hours a month; Postgres; key-value | Not stated [?] | Sleeps after 15 minutes and takes about a minute to wake. **No free background workers.** Postgres is **deleted after 30 days** plus 14 days' grace. SMTP ports are blocked [O: [free plan](https://render.com/docs/free)] | Fallback, API only |
| **Railway** | $5 of usage a month; sleeps when idle | No [O: [free plan](https://docs.railway.com/pricing/free-plan)] | $5 does not cover several always-on services | Alternative to Render |
| **Koyeb** | Unclear | Yes: $29 temporary hold [O: [pricing FAQ](https://www.koyeb.com/docs/faqs/pricing)] | Its own pages disagree. New sign-ups reportedly restricted since joining Mistral AI [3P: [getdeploying](https://getdeploying.com/koyeb)] | Rejected |
| **Fly.io** | $5 monthly credit, since November 2026 | Yes [O: [pricing](https://fly.io/pricing)] | After the credit it **moves to paid usage** rather than stopping [O: [announcement](https://fly.io/changelog/introducing-the-free-plan.md)] | Rejected |
| **Oracle Always Free** | Arm VM, 2 OCPUs and 12 GB [O: [resources](https://docs.oracle.com/iaas/Content/FreeTier/resourceref.htm)] | Yes [O: [FAQ](https://www.oracle.com/in/cloud/free/faq/)] | Allowance was halved in June 2026 [3P: [InfoQ](https://infoq.com/news/2026/07/oracle-cloud-free-tier-limits/)]. Idle machines can be reclaimed | Best capacity, but needs a card. **Your choice, not assumed** |
| **Cloudflare** | Static files free and unlimited [O: [billing](https://developers.cloudflare.com/workers/static-assets/billing-and-limitations/)] | Not stated [?] | Workers allow 10 ms CPU and 128 MB, so FastAPI does not fit [O: [limits](https://developers.cloudflare.com/workers/platform/limits/)] | Fallback, dashboard only |

### 3.4 Database and queue

| Service | Free limits | Card? | Verdict |
|---|---|---|---|
| **Neon** | 1 GB and 100 CU-hours per project; sleeps after 5 minutes [O: [limits](https://neon.com/faqs/free-plan-limits-and-quotas)] | No [O] | **Fallback database** |
| **Supabase** | 500 MB, two projects [O: [billing](https://supabase.com/docs/guides/platform/billing-on-supabase)]; paused after a week of low activity [O: [pausing](https://supabase.com/docs/guides/platform/free-project-pausing)] | Not stated [?] | Second choice; pausing would break a demo |
| **Render Postgres** | 1 GB, 30-day life | Not stated [?] | Rejected; the audit trail must last |
| **Upstash Redis** | 256 MB, 500,000 commands a month [O: [pricing](https://upstash.com/pricing/redis.md)] | No [O: [billing](https://upstash.com/docs/redis/overall/billing)] | Not needed |

**Two calculations that shaped the design**

- *Upstash:* 500,000 commands a month is one every five seconds. A constantly polling worker could use that while doing nothing.
- *Neon:* the smallest compute (0.25 CU) running all month uses about 183 CU-hours, and the free limit is 100. A worker that keeps a connection open would exhaust it in about 17 days. In the fallback, the worker must therefore stop when the API sleeps.

### 3.5 Webhooks to a laptop

| Option | Finding | Verdict |
|---|---|---|
| Polling (reconciler) | No setup; up to two minutes' delay | **Always on** |
| Cloudflare quick tunnel | No account or domain. The address changes at each start, and there is no uptime guarantee [O: [quick tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)] | **Optional** |
| Cloudflare named tunnel | Fixed address, but needs a domain on Cloudflare [O: [setup](https://developers.cloudflare.com/tunnel/get-started/)] | Later, if you have a domain |

The tunnel points at a second API port that serves **only** `/api/v1/webhooks/github`. A script updates the webhook address of both GitHub Apps when the tunnel starts.

### 3.6 Kubernetes

| Option | For | Against | Verdict |
|---|---|---|---|
| **k3d** | Light single-node store, registry support | k3s differs slightly from upstream | **Primary** |
| **kind** | Closest to upstream Kubernetes, common in CI | Expected to use more memory | **Fallback** |
| Minikube | Many add-ons, good for learning | Add-ons we do not need | Rejected |
| Managed Kubernetes | Realistic | No card-free permanent option identified; not researched in depth | Rejected for v1 |

Argo CD should run in k3d with its non-HA manifests and unused parts (Dex, notifications, ApplicationSet) turned off. The three newest minor versions get fixes ([3P: [endoflife.date](https://endoflife.date/argo-cd)]); 3.4 to 3.6 today. **Not yet proven on this laptop;** Phase 5 starts with that test.

### 3.7 n8n

Community edition is free to self-host. It lacks environments, Git-based version control and external secret stores [O: [editions](https://docs.n8n.io/hosting/community-edition-features)]. We therefore export workflows as JSON into the repository and review them there. The [Sustainable Use License](https://docs.n8n.io/n8n-community-license/community-license) covers this use but is not an open-source licence.

### 3.8 OpenTofu

It runs on the laptop. CI runs only format, validation and tests, with no credentials. State is encrypted, stays out of Git, and is backed up. See ADR-013.

## 4. Local architecture for 16 GB RAM and 256 GB storage

### 4.1 Compose profiles

| Profile | Services | Needed from |
|---|---|---|
| `core` | PostgreSQL, API, worker, dashboard | Phase 3 |
| `tunnel` | cloudflared | Optional |
| `automation` | n8n | Phase 4 |
| `monitoring` | Grafana and Jaeger (Prometheus runs in the cluster) | Phase 6 |
| *(separate)* | k3d cluster: `make cluster-up` / `make cluster-stop` | Phase 5 |

The k3d cluster joins the same Docker network as Compose, so OP.see can reach Argo CD without opening it to the laptop's network.

### 4.2 Memory plan

These are **limits we will set, not measurements**. Each phase measures real use and updates the table.

**Measured in Phase 1:** each demo service uses 35 to 38 MB when idle, against its 96 MB limit (cloud workspace, stand-in base image, no load).

**Measured on 2026-12-31 in the cloud workspace, with all six services running and traffic:** API 100 MB, worker 91 MB (without a real Trivy scan), k3s with its pods' overhead 982 MB, Argo CD 389 MB, Prometheus 97 MB, Jaeger 55 MB, Redis 12 MB. PostgreSQL showed 359 MB, which counts its shared memory several times. n8n and Grafana were not part of this run. Not yet measured on the laptop.

| Component | Limit (MB) |
|---|--:|
| PostgreSQL | 384 |
| API | 256 |
| Worker, including Trivy scans | 1,024 |
| Dashboard (static files) | 64 |
| cloudflared | 64 |
| n8n | 768 |
| Prometheus, Grafana, Jaeger | 1,152 |
| k3s node | 1,200 |
| Argo CD | 900 |
| 8 demo pods at 96 MB (dev 2, staging 2, prod-sim 4) | 768 |

| Working mode | Total | Use |
|---|--:|---|
| `core` + tunnel | 1.8 GB | Phase 3 |
| `core` + tunnel + n8n | 2.5 GB | Phase 4 |
| `core` + cluster | 4.5 GB | Phase 5 daily work |
| `core` + cluster + monitoring | 5.4 GB | Phase 6 |
| Everything | 6.2 GB | Final demonstration |

Suggested `%UserProfile%\.wslconfig`:

```ini
[wsl2]
memory=8GB
processors=8
swap=4GB
```

That leaves about 8 GB for Windows, the editor and a browser. "Everything" leaves little spare inside WSL, so close other heavy programs, especially local AI models, before a demonstration.

**If memory runs out:** stop monitoring, then n8n, then reduce `prod-sim` to one replica, then move Kubernetes to Codespaces.

### 4.3 Disk plan

| Item | Budget |
|---|--:|
| Images and build cache | 20 GB |
| k3d images and volumes | 10 GB |
| Database, metrics (7 days), Trivy database | 5 GB |
| Source and tools | 5 GB |
| **Total** | **40 GB** |

Have at least 60 GB free before Phase 1. WSL's virtual disk grows but does not shrink by itself, so clean up regularly with `docker system prune`. Keep the code in the WSL file system (`~/code/opsee`), not under `/mnt/c`, because file access across the boundary is much slower.

### 4.4 Laptop readiness check

**Status: done, with one open value.** The owner ran these commands on 2026-12-30. They only read information.

```powershell
wsl --version
wsl --list --verbose
docker version --format '{{.Server.Version}}'
docker compose version
git --version
Get-PSDrive C | Select-Object @{n='FreeGB';e={[math]::Round($_.Free/1GB)}}
Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber, @{n='TotalRamGB';e={[math]::Round($_.TotalVisibleMemorySize/1MB,1)}}, @{n='FreeRamGB';e={[math]::Round($_.FreePhysicalMemory/1MB,1)}}
```

Compared with the first version of this section, `docker compose version`, the Windows build and total memory were added, because the check needs them.

| Item | Needed | Result | Verdict |
|---|---|---|---|
| Processor | Not set | 18 logical processors, idle | Good |
| Windows version | Windows 11 build 22631 or later | Windows 11, newer than required | Good |
| WSL version | 2.1.5 or later | 2.4 | Good |
| WSL distribution | One Linux distribution on version 2 | Ubuntu, version 2, stopped | Good |
| Docker Desktop and Engine | Engine responds | Installed, **not running**, so the engine version is unknown | Open; not needed on the laptop in Phase 1 |
| Docker Compose | v2 or later | v5 | Good |
| Git | Installed | 2.51 | Good |
| Free disk space | 60 GB | 140 GB free of 476 GB | Good |
| Total memory | 16 GB | 15.5 GB usable | Good |
| Free memory | 8 GB before the Phase 5 or 6 working modes | **4.1 GB** with Docker and WSL stopped | **Too low for Phase 5** |

The disk is about 476 GB, not the 256 GB in the original brief.

**What the memory result means.** The Phase 3 mode (1.8 GB) fits. The daily Phase 5 mode (4.5 GB) does not fit in 4.1 GB, even before Docker's own use. Before Phase 5, either close enough programs to have 8 GB free, or run Kubernetes in Codespaces, which is the fallback. Task 5.1 decides with real measurements.

**Owner's limits for the laptop (2026-12-30).** Work stays inside `opsee/`. Only Git, editing and single lightweight checks run there. Image builds, several services at once, databases and full test runs go to CI or a cloud workspace.

**Where the repository is.** In a Windows folder, so that it can be shared with the assistant. This replaces the earlier advice to keep it inside WSL. File access from WSL is slower there, which does not matter while builds run elsewhere.

Exact builds and folder names are left out because this document will be public.

**If something is missing:** nothing is installed or changed without approval. A shortfall is recorded here with the options.

## 5. Fallback architecture

| Part | Where | What changes |
|---|---|---|
| API and worker | One Render free service | The worker runs inside the API process and stops when it sleeps |
| Database | Neon | Direct connection, because the queue uses `LISTEN/NOTIFY` |
| Dashboard | Cloudflare static assets | Must be proxied to keep the same origin |
| Image scan | A GitHub Actions job in an OP.see-owned repository | Trivy is unlikely to fit in 512 MB |
| n8n | Laptop | Messages only while the laptop is on |
| Kubernetes and Argo CD | Codespaces | About 60 hours a month |

**What gets worse:** the first request takes about a minute, webhooks time out while the service sleeps (reconciliation recovers them), and work happens only while the service is awake. It suits a public link, not reliable operation.

**Change to the fallback when** measured memory stays above 7 GB in the working mode a phase needs, or the laptop is unavailable for more than a week.

## 6. Rules for external services

1. No account, deployment, paid resource or card without the owner's explicit approval.
2. Record the date and source for every limit relied on.
3. Everything must still run locally if a hosted service disappears.
