# Phase 0 verification

These scripts reproduce the results quoted in `docs/PHASE_0_REPORT.md`. They need Python 3.12+, PostgreSQL 16 and, for diagrams, Node.js.

```bash
# 1. Throwaway PostgreSQL (any PostgreSQL 16 superuser connection works)
docker run --rm -d --name opsee-check -e POSTGRES_PASSWORD=check -p 127.0.0.1:55432:5432 postgres:16
export PGHOST=127.0.0.1 PGPORT=55432 PGUSER=postgres PGPASSWORD=check

# 2. Tools
python3 -m venv .venv && . .venv/bin/activate
pip install -r verification/phase-0/requirements.txt
npm install -g @mermaid-js/mermaid-cli@11.16.0

# 3. Run
verification/phase-0/run_all.sh /tmp/opsee-results

# 4. Clean up
docker stop opsee-check
```

The password is only for this local throwaway container. The scripts drop and recreate a database called `opsee_check`; do not point them at a server you care about.

| Script | Checks |
|---|---|
| `db_checks.py` | Loads the SQL from `docs/DATABASE_DESIGN.md`, then tries operations that must fail and operations that must work. Key probes also check *why* an operation was refused |
| `queue_spike.py` | Whether Procrastinate jobs commit and roll back with our own rows |
| `consistency.py` | States, tables, requirements, references, examples, diagrams and owner decisions across the documents |
| `history_secret_scan.py` | Every file version in the local Git history. Run it separately |

## Two recorded runs

| Run | Git reference | Output | Database | Queue | Consistency |
|---|---|---|---|---|---|
| First report | tag `phase-0-initial` | `results-initial/` | 16 refused, 7 accepted, 2 tamper | 3 of 3 | 36 of 36 |
| After owner review | branch `phase-0-owner-review` | `results/` | 45 refused, 18 accepted, 2 tamper | 3 of 3 | 45 of 45 |

To reproduce the first run, check out its own documents and scripts:

```bash
git worktree add ../opsee-initial phase-0-initial
../opsee-initial/verification/phase-0/run_all.sh /tmp/opsee-initial-results
```

The first run was originally done with shell scripts. They were rewritten in Python so that they work on any machine, with the same probes, and give the same counts.

Timings and the PostgreSQL patch version can differ on your machine; the `RESULT` lines should not. Without `mmdc` the diagram checks are skipped, and the script says so.
