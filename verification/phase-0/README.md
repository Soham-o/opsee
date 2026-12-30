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
| `db_checks.py` | Loads the SQL from `docs/DATABASE_DESIGN.md`, then tries operations that must fail and operations that must work |
| `queue_spike.py` | Whether Procrastinate jobs commit and roll back with our own rows |
| `consistency.py` | States, tables, requirements, references, examples and diagrams across the documents |

`results/` holds the actual output of the recorded run. Timings and the PostgreSQL patch version can differ on your machine; the `RESULT` lines should not.
