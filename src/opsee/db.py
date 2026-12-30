"""Connections, transactions and migrations. Plain SQL: the rules live in the schema (ADR-018)."""

from __future__ import annotations

import contextlib
import hashlib
from collections.abc import Iterator
from importlib import resources
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

Row = dict[str, Any]
Conn = psycopg.Connection[Row]
MIGRATION_LOCK = 727000


def open_pool(dsn: str, *, size: int = 10, role: str | None = None) -> ConnectionPool[Conn]:
    def configure(conn: Conn) -> None:
        if role:
            conn.execute(psycopg.sql.SQL("SET ROLE {}").format(psycopg.sql.Identifier(role)))
            conn.commit()

    return ConnectionPool(dsn, min_size=1, max_size=size, open=True, timeout=5, configure=configure,
                          connection_class=psycopg.Connection[Row], kwargs={"row_factory": dict_row})  # fmt: skip


def one(conn: Conn, sql: str, *args: Any) -> Row:
    row = conn.execute(sql, args).fetchone()
    if row is None:
        raise LookupError("expected one row")
    return row


def maybe(conn: Conn, sql: str, *args: Any) -> Row | None:
    return conn.execute(sql, args).fetchone()


def many(conn: Conn, sql: str, *args: Any, named: dict[str, Any] | None = None) -> list[Row]:
    return conn.execute(sql, args if named is None else named).fetchall()


def migrations() -> list[tuple[str, str]]:
    folder = resources.files("opsee") / "migrations"
    return sorted((f.name, f.read_text(encoding="utf-8")) for f in folder.iterdir() if f.name.endswith(".sql"))


@contextlib.contextmanager
def _migrating(dsn: str) -> Iterator[Conn]:
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        yield conn


def migrate(dsn: str) -> list[str]:
    """Apply new migrations in one transaction. A changed old migration is an error, not a surprise."""
    applied = []
    with _migrating(dsn) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, sha256 text NOT NULL,"
                     " applied_at timestamptz NOT NULL DEFAULT now())")  # fmt: skip
        known = {r["name"]: r["sha256"] for r in many(conn, "SELECT name, sha256 FROM schema_migrations")}
        for name, sql in migrations():
            digest = hashlib.sha256(sql.encode()).hexdigest()
            if name in known:
                if known[name] != digest:
                    raise RuntimeError(f"migration {name} was changed after it was applied")
                continue
            conn.execute(sql.encode())
            conn.execute("INSERT INTO schema_migrations (name, sha256) VALUES (%s, %s)", (name, digest))
            applied.append(name)
        # Tables created by later migrations and by the job queue.
        conn.execute("GRANT USAGE ON SCHEMA public TO opsee_app")
        conn.execute("GRANT SELECT ON schema_migrations TO opsee_app")
    return applied


def is_current(conn: Conn) -> bool:
    known = {r["name"] for r in many(conn, "SELECT name FROM schema_migrations")}
    return known >= {name for name, _ in migrations()}
