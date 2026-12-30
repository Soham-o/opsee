"""The job queue and every job. Procrastinate stores jobs in PostgreSQL, in our own transactions."""

from __future__ import annotations

import functools
import json
import logging
from collections.abc import Callable
from typing import Any

import procrastinate
from psycopg.types.json import Jsonb

from opsee import deploy, evidence, incidents, intake, telemetry
from opsee.core import SYSTEM, Context, audit
from opsee.db import Conn, maybe, one
from opsee.errors import Problem, TemporaryFailure

log = logging.getLogger("opsee.worker")
QUEUE = "opsee"
JobFunction = Callable[..., Any]


class ProcrastinateQueue:
    def __init__(self, app: procrastinate.App) -> None:
        self._app = app

    def enqueue(self, conn: Conn, task: str, *, key: str | None = None, delay: int = 0, **args: str | int) -> None:
        """Adds a job in the caller's transaction. A job with the same key that still waits is enough."""
        if key and maybe(conn, "SELECT 1 AS x FROM procrastinate_jobs WHERE queueing_lock = %s AND status = 'todo'", key):
            return
        options: dict[str, Any] = {"queue": QUEUE, "connection": conn, "queueing_lock": key}
        if delay:
            options["schedule_in"] = {"seconds": delay}
        with conn.transaction():
            try:
                self._app.configure_task(task, **options).defer(**args)
            except procrastinate.exceptions.AlreadyEnqueued:
                return


def deliver_notification(ctx: Context, notification_id: str) -> str:
    with ctx.tx() as conn:
        row = one(conn, "UPDATE notifications SET attempts = attempts + 1 WHERE id = %s RETURNING *", notification_id)
    if row["delivered_at"] or row["gave_up_at"]:
        return "nothing to do"
    event = {
        "id": str(row["id"]),
        "type": row["event_type"],
        "version": 1,
        "occurred_at": row["created_at"].isoformat(),
        **row["payload"],
    }
    try:
        ctx.notifier.send(str(row["id"]), json.dumps(event, separators=(",", ":")).encode())
    except TemporaryFailure as error:
        with ctx.tx() as conn:
            stop = row["attempts"] >= ctx.settings.notification_attempts
            conn.execute("UPDATE notifications SET last_error = %s, gave_up_at = CASE WHEN %s THEN now() END WHERE id = %s",
                         (telemetry.redact(str(error))[:300], stop, notification_id))  # fmt: skip
            if stop:
                audit(
                    conn,
                    SYSTEM,
                    "notification.gave_up",
                    "notification",
                    row["id"],
                    row["payload"]["correlation_id"],
                    event=row["event_type"],
                )
                return "gave up"
            ctx.queue.enqueue(conn, "deliver_notification", key=f"notify:{notification_id}:{row['attempts']}", delay=min(5 * 2 ** row["attempts"], 1200),
                              notification_id=notification_id)  # fmt: skip
        return "will retry"
    with ctx.tx() as conn:
        conn.execute("UPDATE notifications SET delivered_at = now() WHERE id = %s", (notification_id,))
    return "delivered"


def refresh_gauges(ctx: Context) -> None:
    with ctx.tx() as conn:
        for level in ("low", "medium", "high", "critical"):
            count = one(conn, "SELECT count(*) AS n FROM incidents WHERE resolved_at IS NULL AND severity = %s", level)["n"]
            telemetry.OPEN_INCIDENTS.labels(level).set(count)
        telemetry.PENDING_APPROVALS.set(one(conn, "SELECT count(*) AS n FROM approval_requests WHERE status = 'pending'")["n"])
        lag = maybe(conn, "SELECT extract(epoch FROM now() - updated_at) AS s FROM sync_cursors WHERE name = 'reconciler'")
        telemetry.RECONCILER_LAG.set(float(lag["s"]) if lag else 0)


def clean_up(ctx: Context) -> None:
    """Retention, as docs/DATABASE_DESIGN.md section 7 describes it."""
    with ctx.tx() as conn:
        conn.execute(
            "UPDATE webhook_deliveries SET payload = NULL WHERE payload IS NOT NULL AND received_at < now() - interval '30 days'"
        )
        conn.execute("DELETE FROM idempotency_keys WHERE created_at < now() - interval '24 hours'")
        conn.execute("DELETE FROM user_sessions WHERE expires_at < now() - interval '7 days'")
        conn.execute("DELETE FROM login_attempts WHERE expires_at < now()")


JOBS: dict[str, JobFunction] = {
    "ingest_run": intake.ingest_run,
    "collect_evidence": evidence.collect,
    "auto_promote": deploy.auto_promote,
    "evaluate_deployment": deploy.evaluate_deployment,
    "confirm_deployment": functools.partial(deploy.evaluate_deployment, before_commit=True),
    "apply_gitops": deploy.apply_gitops,
    "watch_deployment": deploy.watch,
    "start_rollback": deploy.start_rollback,
    "deliver_notification": deliver_notification,
    "reconcile_github": intake.reconcile_github,
    "reconcile_gitops": incidents.reconcile_gitops,
    "rescue_stuck": incidents.rescue_stuck,
    "expire_approvals": deploy.expire_approvals,
    "rescan_live": incidents.rescan_live,
    "refresh_gauges": refresh_gauges,
    "clean_up": clean_up,
}
PERIODIC = {"reconcile_github": "*/2 * * * *", "reconcile_gitops": "*/2 * * * *", "rescue_stuck": "* * * * *", "expire_approvals": "* * * * *",
            "refresh_gauges": "* * * * *", "rescan_live": "17 3 * * *", "clean_up": "41 3 * * *"}  # fmt: skip


def correlation_of(ctx: Context, args: dict[str, Any]) -> str:
    with ctx.tx() as conn:
        if "deployment_id" in args:
            row = maybe(
                conn,
                "SELECT r.correlation_id FROM deployments d JOIN releases r ON r.id = d.release_id WHERE d.id = %s",
                args["deployment_id"],
            )
        elif "release_id" in args:
            row = maybe(conn, "SELECT correlation_id FROM releases WHERE id = %s", args["release_id"])
        else:
            row = None
    return str(row["correlation_id"]) if row else ""


def run_job(ctx: Context, name: str, args: dict[str, Any]) -> Any:
    with telemetry.follow(f"job {name}", correlation_of(ctx, args)):
        telemetry.JOBS.labels(name).inc()
        try:
            result = JOBS[name](ctx, **args)
        except Problem as problem:
            log.warning("job %s refused: %s", name, problem)
            return problem.code
        except Exception:
            telemetry.JOB_FAILURES.labels(name).inc()
            log.exception("job %s failed", name)
            raise
        if name not in PERIODIC:
            log.info("job %s: %s", name, result)
        return result


def create_app(connector: procrastinate.BaseConnector, context: Callable[[], Context]) -> procrastinate.App:
    app = procrastinate.App(connector=connector)

    def register(name: str) -> None:
        def body(**args: Any) -> None:
            args.pop("timestamp", None)
            run_job(context(), name, args)

        retry = procrastinate.RetryStrategy(max_attempts=5, exponential_wait=3)
        task = app.task(name=name, queue=QUEUE, retry=retry)(body)
        if name in PERIODIC:
            app.periodic(cron=PERIODIC[name], periodic_id=name)(task)  # type: ignore[arg-type]

    for name in JOBS:
        register(name)
    return app


def record_receipt(conn: Conn, notification_id: Any, receipt: dict[str, Any]) -> bool:
    row = maybe(
        conn, "UPDATE notifications SET receipt = coalesce(receipt, %s) WHERE id = %s RETURNING id", Jsonb(receipt), notification_id
    )
    return row is not None
