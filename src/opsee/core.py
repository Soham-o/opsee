"""Shared building blocks: the context, transactions, audit events, notifications and state changes."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import json
import uuid
from collections.abc import Iterator
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from opsee import ports, telemetry
from opsee.config import Settings
from opsee.db import Conn, Row, maybe, one
from opsee.domain import states
from opsee.errors import conflict


@dataclasses.dataclass(frozen=True)
class Actor:
    type: str  # user, system, token or github
    id: str


SYSTEM = Actor("system", "opsee")
NOBODY = "00000000-0000-0000-0000-000000000000"  # correlation of events that belong to no release


@dataclasses.dataclass
class Context:
    settings: Settings
    pool: ConnectionPool[Conn]
    queue: ports.JobQueue
    github: ports.GitHub
    registry: ports.Registry
    attestations: ports.Attestations
    scanner: ports.Scanner
    gitops: ports.GitOps
    argo: ports.Argo
    health: ports.Health
    metrics: ports.Metrics
    notifier: ports.Notifier

    @contextlib.contextmanager
    def tx(self) -> Iterator[Conn]:
        """One transaction. Never call an outside system inside it: the audit lock is held until it ends."""
        with self.pool.connection() as conn, conn.transaction():
            yield conn

    def now(self) -> dt.datetime:
        return dt.datetime.now(dt.UTC)


def audit(conn: Conn, actor: Actor, action: str, entity: str, entity_id: Any, correlation: Any, **data: Any) -> None:
    conn.execute(
        "INSERT INTO audit_events (actor_type, actor_id, action, entity_type, entity_id, correlation_id, data,"
        " seq, occurred_at, prev_hash, hash) VALUES (%s,%s,%s,%s,%s,%s,%s, 0, now(), '', '')",
        (actor.type, actor.id, action, entity, entity_id, correlation, Jsonb(json.loads(json.dumps(data, default=str)))),
    )


def notify(ctx: Context, conn: Conn, event: str, dedupe: str, correlation: Any, **data: Any) -> None:
    """Queue a message. No report, finding or secret goes into it: chat channels are widely readable."""
    row = maybe(conn, "INSERT INTO notifications (event_type, dedupe_key, payload) VALUES (%s,%s,%s)"
                " ON CONFLICT (dedupe_key) DO NOTHING RETURNING id, created_at", event, dedupe,
                Jsonb(json.loads(json.dumps({"correlation_id": correlation, "data": data}, default=str))))  # fmt: skip
    if row:
        ctx.queue.enqueue(conn, "deliver_notification", key=f"notify:{row['id']}", notification_id=str(row["id"]))


def lock_release(conn: Conn, release_id: Any) -> Row:
    return one(conn, "SELECT * FROM releases WHERE id = %s FOR UPDATE", release_id)


def lock_deployment(conn: Conn, deployment_id: Any) -> Row:
    """Always lock the release first, so two jobs can never wait for each other."""
    release = one(conn, "SELECT release_id FROM deployments WHERE id = %s", deployment_id)
    lock_release(conn, release["release_id"])
    return one(conn, "SELECT d.*, r.correlation_id, r.number, r.status AS release_status, s.slug AS service, s.image_repository,"
               " e.slug AS environment, e.is_production, e.rank, a.digest, se.gitops_path, se.argocd_app, se.health_url,"
               " se.policy_version_id FROM deployments d JOIN releases r ON r.id = d.release_id"
               " JOIN services s ON s.id = d.service_id JOIN environments e ON e.id = d.environment_id"
               " JOIN artifacts a ON a.id = d.artifact_id JOIN service_environments se"
               " ON se.service_id = d.service_id AND se.environment_id = d.environment_id"
               " WHERE d.id = %s FOR UPDATE OF d", deployment_id)  # fmt: skip


def move_release(conn: Conn, release: Row, status: str, actor: Actor = SYSTEM, reason: str | None = None) -> None:
    try:
        states.check_release(release["status"], status)
    except states.IllegalTransition as error:
        raise conflict("illegal_transition", str(error)) from error
    conn.execute("UPDATE releases SET status = %s, status_reason = %s WHERE id = %s", (status, reason, release["id"]))
    audit(conn, actor, f"release.{status}", "release", release["id"], release["correlation_id"],
          previous=release["status"], reason=reason)  # fmt: skip
    telemetry.RELEASES.labels(status).inc()
    release["status"] = status


def move_deployment(conn: Conn, dep: Row, status: str, actor: Actor = SYSTEM, reason: str | None = None, **data: Any) -> None:
    try:
        states.check_deployment(dep["status"], status)
    except states.IllegalTransition as error:
        raise conflict("illegal_transition", str(error)) from error
    final = not states.DEPLOYMENT[status]
    conn.execute("UPDATE deployments SET status = %s, failure_reason = coalesce(%s, failure_reason),"
                 " finished_at = CASE WHEN %s THEN now() END WHERE id = %s", (status, reason, final, dep["id"]))  # fmt: skip
    audit(conn, actor, f"deployment.{status}", "deployment", dep["id"], dep["correlation_id"], previous=dep["status"],
          environment=dep["environment"], kind=dep["kind"], digest=dep["digest"], reason=reason, **data)  # fmt: skip
    if final:
        telemetry.DEPLOYMENTS.labels(dep["environment"], dep["kind"], status).inc()
    dep["status"] = status


def as_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None
