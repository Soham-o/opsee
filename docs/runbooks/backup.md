# Runbook: backup and restore

A backup holds releases, evidence, decisions and the audit trail. It holds no keys, but it does hold names and reasons, so treat it as confidential. `./secrets` and the OpenTofu passphrase need their own copy in a password manager.

**Back up:** `make backup` writes `backups/opsee-TIME.dump`. Do it daily while OP.see is used, and before every update.

**Restore into a new, empty database:**

```bash
docker compose stop api worker
docker compose exec postgres createdb -U opsee_owner opsee_restored
docker compose exec -T postgres pg_restore -U opsee_owner --exit-on-error --no-owner -d opsee_restored < backups/FILE.dump
docker compose exec postgres psql -U opsee_owner -d opsee_restored -c "SELECT * FROM audit_verify()"    # must return no rows
```

Then rename: `opsee` to `opsee_old`, `opsee_restored` to `opsee` (`ALTER DATABASE ... RENAME TO ...` from the database `postgres`), and `docker compose up -d`. Delete the old one only after `make audit` reports `"intact": true`.

**After a restore,** OP.see finds newer builds at GitHub by itself. Deployments made after the backup are unknown to it, so it opens "unmanaged change" incidents for them. That is correct: check them one by one.

With PostgreSQL's tools on the computer, `tools/backup.py` does the same and also compares row counts and hashes. That tool was tested against a running system; the commands above have not been run on the laptop yet.
