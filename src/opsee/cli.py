"""The `opsee` command: migrate, api, worker, and the few things that only the server's owner may do."""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import logging
import os
import pathlib
import signal
import sys
from typing import Any

import procrastinate
import psycopg
import yaml
from psycopg.rows import dict_row

from opsee import assembly, registry, telemetry
from opsee.access import issue_token
from opsee.config import Settings, load
from opsee.core import SYSTEM, Actor, audit
from opsee.db import Conn, many, maybe, migrate, one
from opsee.domain.policy import content_hash

log = logging.getLogger("opsee.cli")


def _owner(settings: Settings) -> Conn:
    return psycopg.connect(settings.database_url, row_factory=dict_row)


def do_migrate(settings: Settings) -> None:
    """Runs as the schema owner. The API and worker use a role that cannot change the schema or delete history."""
    with _owner(settings) as conn:
        fresh = one(conn, "SELECT to_regclass('procrastinate_jobs') IS NULL AS x")["x"]
    applied = migrate(settings.database_url)
    if fresh:
        app = procrastinate.App(connector=assembly.connector(settings))
        with app.open():
            app.schema_manager.apply_schema()
    with _owner(settings) as conn:
        conn.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON procrastinate_jobs, procrastinate_events, procrastinate_periodic_defers,"
                     " procrastinate_workers TO opsee_app")  # fmt: skip
        conn.execute("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO opsee_app")
        for slug, rank, production in (("dev", 1, False), ("staging", 2, False), ("prod-sim", 3, True)):
            conn.execute(
                "INSERT INTO environments (slug, rank, is_production) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                (slug, rank, production),
            )
        password = settings.service_password.get_secret_value()
        if password:
            # API and worker sign in as this role, so not even a stolen connection can change the schema or history.
            conn.execute(psycopg.sql.SQL("ALTER ROLE opsee_app LOGIN PASSWORD {}").format(psycopg.sql.Literal(password)))
    print(f"applied: {', '.join(applied) or 'nothing new'}")


def bootstrap(settings: Settings, github_id: int, login: str) -> None:
    """The first administrator. Refused once there is one, so a leaked shell command cannot add another quietly."""
    with _owner(settings) as conn:
        if maybe(conn, "SELECT 1 AS x FROM users WHERE is_platform_admin AND is_active AND github_user_id <> %s", github_id):
            sys.exit("there is an administrator already")
        user = one(conn, "INSERT INTO users (github_user_id, github_login, is_platform_admin) VALUES (%s,%s,true) ON CONFLICT (github_user_id)"
                   " DO UPDATE SET is_platform_admin = true RETURNING id", github_id, login)  # fmt: skip
        audit(conn, SYSTEM, "admin.bootstrapped", "user", user["id"], user["id"], github_user_id=github_id)
    print(f"{login} is now platform administrator. This grants no team role.")


def apply_setup(settings: Settings, path: pathlib.Path) -> None:
    """Teams, policies, trusted commits and services from one reviewed file. Safe to run again."""
    wanted: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    with _owner(settings) as conn:
        admin = maybe(conn, "SELECT id FROM users WHERE is_platform_admin AND is_active ORDER BY created_at LIMIT 1")
        if admin is None:
            sys.exit("run `opsee admin bootstrap` first")
        actor = Actor("user", str(admin["id"]))
        for member in wanted.get("members", []):
            registry.set_member(conn, member["team"], member["github_id"], member["login"], member["roles"], True, actor)
        documents = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted((path.parent / "policies").glob("*.yaml"))]
        for document in [*wanted.get("policies", []), *documents]:
            digest = content_hash(document)
            if not maybe(
                conn, "SELECT 1 AS x FROM policy_versions WHERE name = %s AND content_sha256 = %s", document["name"], digest
            ):
                registry.publish_policy(conn, document["name"], document, actor)
        for item in wanted.get("trusted_workflows", []):
            new = registry.Workflow.model_validate(item)
            if not maybe(
                conn,
                "SELECT 1 AS x FROM trusted_workflow_versions WHERE workflow_path = %s AND commit_sha = %s",
                new.workflow_path,
                new.commit_sha,
            ):
                registry.trust(conn, new, actor)
        for item in wanted.get("services", []):
            places = item.pop("environments", {})
            service = registry.NewService.model_validate(item)
            if not maybe(conn, "SELECT 1 AS x FROM services WHERE slug = %s", service.slug):
                registry.create_service(conn, service, actor)
            for slug, place in places.items():
                registry.set_environment(conn, service.slug, slug, registry.Place.model_validate(place), actor)
    print("setup applied")


def machine_token(settings: Settings, days: int) -> None:
    """A new token for n8n, printed once. It can read waiting approvals and report what was sent; it can decide nothing."""
    with _owner(settings) as conn:
        admin = maybe(conn, "SELECT id FROM users WHERE is_platform_admin AND is_active ORDER BY created_at LIMIT 1")
        if admin is None:
            sys.exit("run `opsee admin bootstrap` first")
        actor = Actor("user", str(admin["id"]))
        for old in many(
            conn, "UPDATE api_tokens SET revoked_at = now() WHERE starts_with(name, 'n8n-') AND revoked_at IS NULL RETURNING id"
        ):
            audit(conn, actor, "token.revoked", "token", old["id"], old["id"])
        name = f"n8n-{dt.datetime.now(dt.UTC):%Y%m%d-%H%M%S-%f}"  # names stay in the history and are never used twice
        _, value = issue_token(conn, name, ["approvals:read", "notifications:receipt"], days, actor)
    print(value)


def verify_audit(settings: Settings) -> None:
    with _owner(settings) as conn:
        broken = maybe(conn, "SELECT broken_seq FROM audit_verify()")
        head = maybe(conn, "SELECT seq, hash FROM audit_events ORDER BY seq DESC LIMIT 1")
    print(json.dumps({"intact": broken is None, "broken_seq": broken and broken["broken_seq"], "head": head}))
    if broken:
        sys.exit(1)


def run_api(settings: Settings, host: str, port: int, metrics_port: int) -> None:
    import uvicorn
    from prometheus_client import start_http_server

    from opsee.api import create_app

    telemetry.configure_tracing(settings.otlp_endpoint, "opsee-api")
    if metrics_port:
        start_http_server(metrics_port, addr=host, registry=telemetry.REGISTRY)  # its own port, so a proxy never exposes it
    ctx = assembly.build(settings)
    uvicorn.run(create_app(ctx, assembly.sign_in(settings)), host=host, port=port, log_config=None, server_header=False, access_log=False,
                proxy_headers=False, limit_concurrency=200)  # fmt: skip


def run_worker(settings: Settings, host: str, metrics_port: int, concurrency: int) -> None:
    from prometheus_client import start_http_server

    from opsee.worker import create_app, refresh_gauges

    telemetry.configure_tracing(settings.otlp_endpoint, "opsee-worker")
    if metrics_port:
        start_http_server(metrics_port, addr=host, registry=telemetry.REGISTRY)
    ctx = assembly.build(settings, size=concurrency + 2)
    app = create_app(procrastinate.PsycopgConnector(conninfo=settings.database_url), lambda: ctx)

    async def work() -> None:
        asked = asyncio.Event()
        async with app.open_async():
            # The gauges are refreshed once a minute. Until then a new worker would report zeros that nobody measured.
            try:
                await asyncio.to_thread(refresh_gauges, ctx)
            except psycopg.Error:
                log.warning("the first refresh of the gauges failed; the next one follows within a minute")
            running = asyncio.create_task(app.run_worker_async(concurrency=concurrency, fetch_job_polling_interval=1.0,
                                                               shutdown_graceful_timeout=20, install_signal_handlers=False))  # fmt: skip

            def stop() -> None:
                asked.set()
                running.cancel()

            for number in (signal.SIGTERM, signal.SIGINT):
                asyncio.get_running_loop().add_signal_handler(number, stop)
            try:
                await running
            except asyncio.CancelledError:
                pass
            except Exception:
                log.exception("the worker failed")
            if not asked.is_set():
                # For example because the database is gone. Closing its connections could wait for ever, so end at once and
                # visibly: the supervisor starts a new worker, every job can be repeated, and `rescue_stuck` finds lost ones.
                log.error("the worker stopped by itself")
                sys.stdout.flush()
                os._exit(1)

    asyncio.run(work())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="opsee")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="create or update the database")
    api = commands.add_parser("api", help="serve the API and the dashboard")
    worker = commands.add_parser("worker", help="run jobs")
    for item in (api, worker):
        item.add_argument("--host", default="127.0.0.1")
        item.add_argument("--metrics-port", type=int, default=0)
    api.add_argument("--port", type=int, default=8080)
    worker.add_argument("--concurrency", type=int, default=4)
    admin = commands.add_parser("admin", help="for the owner of the server").add_subparsers(dest="action", required=True)
    first = admin.add_parser("bootstrap", help="create the first administrator")
    first.add_argument("--github-id", type=int, required=True)
    first.add_argument("--login", required=True)
    admin.add_parser("setup", help="apply teams, policies and services from a file").add_argument("file", type=pathlib.Path)
    admin.add_parser("machine-token", help="print a new token for n8n and revoke the old one").add_argument(
        "--days", type=int, default=90
    )
    commands.add_parser("verify-audit", help="check the audit chain")
    args = parser.parse_args(argv)

    settings = load()
    telemetry.configure_logging()
    if args.command == "migrate":
        do_migrate(settings)
    elif args.command == "api":
        run_api(settings, args.host, args.port, args.metrics_port)
    elif args.command == "worker":
        run_worker(settings, args.host, args.metrics_port, args.concurrency)
    elif args.command == "verify-audit":
        verify_audit(settings)
    elif args.action == "bootstrap":
        bootstrap(settings, args.github_id, args.login)
    elif args.action == "machine-token":
        machine_token(settings, args.days)
    else:
        apply_setup(settings, args.file)


if __name__ == "__main__":
    main()
