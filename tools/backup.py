"""Backs up and restores the database of OP.see, and proves that a backup is complete.

    python tools/backup.py create  <file>  [--dsn ...]
    python tools/backup.py restore <file>  --dsn ...    into an EMPTY database; refuses anything else

A backup holds no passwords or keys, but it does hold names, reasons and audit entries: store it like other company data.
Set PG_BIN if pg_dump is not in the PATH. docs/runbooks/backup.md shows the commands for Compose.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys

import psycopg

TABLES = (
    "releases",
    "deployments",
    "evidence",
    "policy_evaluations",
    "approval_requests",
    "approval_decisions",
    "incidents",
    "recovery_decisions",
    "audit_events",
)


def program(name: str) -> str:
    return str(pathlib.Path(os.environ["PG_BIN"]) / name) if os.environ.get("PG_BIN") else name


def state(conn: psycopg.Connection[tuple[object, ...]]) -> dict[str, object]:
    """Counts, the newest audit hash, and whether the audit chain is whole."""
    counts = {
        t: conn.execute(psycopg.sql.SQL("SELECT count(*) FROM {}").format(psycopg.sql.Identifier(t))).fetchone()[0] for t in TABLES
    }  # type: ignore[index]
    head = conn.execute("SELECT seq, hash FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
    broken = conn.execute("SELECT broken_seq FROM audit_verify()").fetchone()
    return {"rows": counts, "audit_head": list(head) if head else None, "audit_intact": broken is None}


def create(file: pathlib.Path, dsn: str) -> None:
    """The numbers and the dump come from the same moment, although OP.see keeps running."""
    with psycopg.connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        snapshot = conn.execute("SELECT pg_export_snapshot()").fetchone()
        assert snapshot  # noqa: S101 - PostgreSQL always answers
        subprocess.run([program("pg_dump"), "--format=custom", f"--snapshot={snapshot[0]}", f"--file={file}", dsn], check=True)
        found = state(conn)
    file.with_suffix(file.suffix + ".json").write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(found))


def restore(file: pathlib.Path, dsn: str) -> None:
    with psycopg.connect(dsn) as conn:
        if conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'").fetchone() != (0,):
            sys.exit("refused: the target database is not empty")
        conn.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'opsee_app') THEN CREATE ROLE opsee_app NOLOGIN; END IF; END $$"
        )
    subprocess.run([program("pg_restore"), "--exit-on-error", "--no-owner", f"--dbname={dsn}", str(file)], check=True)
    with psycopg.connect(dsn) as conn:
        found = state(conn)
    numbers = file.with_suffix(file.suffix + ".json")
    expected = json.loads(numbers.read_text(encoding="utf-8")) if numbers.exists() else found
    if not numbers.exists():
        print("there are no stored numbers for this backup, so only the audit chain can be checked")
    if found != expected or not found["audit_intact"]:
        sys.exit(f"the restored data differs from the backup:\n{expected}\n{found}")
    print("restored and checked:", json.dumps(found))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["create", "restore"])
    parser.add_argument("file", type=pathlib.Path)
    parser.add_argument("--dsn", default=os.environ.get("OPSEE_DATABASE_URL", "dbname=opsee"))
    arguments = parser.parse_args()
    (create if arguments.action == "create" else restore)(arguments.file, arguments.dsn)


if __name__ == "__main__":
    main()
