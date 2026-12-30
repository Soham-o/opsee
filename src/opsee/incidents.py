"""Incidents, recovery decisions, drift, and the watchdog for work that got stuck."""

from __future__ import annotations

from typing import Any

from opsee.core import SYSTEM, Actor, Context, audit, notify
from opsee.db import Conn, Row, many, maybe, one
from opsee.errors import conflict, invalid, not_found


def open_incident(ctx: Context, conn: Conn, dep: Row, kind: str, severity: str, summary: str, reason: str | None = None) -> Any:
    row = one(conn, "INSERT INTO incidents (service_id, environment_id, deployment_id, kind, reason_code, severity, summary)"
              " VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id", dep["service_id"], dep["environment_id"], dep["id"], kind, reason,
              severity, summary)  # fmt: skip
    audit(
        conn,
        SYSTEM,
        "incident.opened",
        "incident",
        row["id"],
        dep["correlation_id"],
        kind=kind,
        severity=severity,
        reason_code=reason,
    )
    extra = {"reason_code": reason, "action_required": "recovery_decision"} if kind == "rollback_blocked" else {}
    notify(ctx, conn, "incident.opened", f"incident.opened:{row['id']}", dep["correlation_id"], service=dep["service"],
           environment=dep["environment"], kind=kind, severity=severity,
           review_url=f"{ctx.settings.public_url}/incidents/{row['id']}", **extra)  # fmt: skip
    return row["id"]


def lock(conn: Conn, incident_id: Any) -> Row:
    row = maybe(conn, "SELECT i.*, s.slug AS service, e.slug AS environment, coalesce(r.correlation_id, i.id) AS correlation_id FROM incidents i"
                " JOIN services s ON s.id = i.service_id LEFT JOIN environments e ON e.id = i.environment_id"
                " LEFT JOIN deployments d ON d.id = i.deployment_id LEFT JOIN releases r ON r.id = d.release_id"
                " WHERE i.id = %s FOR UPDATE OF i", incident_id)  # fmt: skip
    if row is None:
        raise not_found()
    return row


def acknowledge(conn: Conn, incident: Row, actor: Actor) -> None:
    if incident["resolved_at"]:
        raise conflict("illegal_transition", "The incident is already closed")
    conn.execute("UPDATE incidents SET acknowledged_at = coalesce(acknowledged_at, now()) WHERE id = %s", (incident["id"],))
    audit(conn, actor, "incident.acknowledged", "incident", incident["id"], incident["correlation_id"])


def decide_recovery(ctx: Context, conn: Conn, incident: Row, user: Row, decision: str, reason: str, target: Any | None) -> Row:
    """Records what a person decided. It deploys nothing: the normal gates still apply afterwards."""
    if incident["resolved_at"]:
        raise conflict("illegal_transition", "The incident is already closed")
    if (decision == "older_safe_version") != (target is not None):
        raise invalid("validation_failed", "older_safe_version needs target_deployment_id, and only that decision takes one")
    if target is not None:
        from opsee.core import lock_deployment
        from opsee.deploy import candidates

        dep = lock_deployment(conn, incident["deployment_id"])
        chosen = next(((r, v) for r, v in candidates(ctx, conn, dep, 50) if str(r["id"]) == str(target)), None)
        if chosen is None:
            raise invalid("validation_failed", "That deployment never succeeded for this service and environment")
        if any(r.result == "deny" and r.rule == "critical_vulnerabilities" for r in chosen[1].rules):
            raise conflict("rollback_blocked", "That version has a known critical vulnerability")
    row = one(conn, "INSERT INTO recovery_decisions (incident_id, decision, target_deployment_id, decided_by, reason)"
              " VALUES (%s,%s,%s,%s,%s) RETURNING *", incident["id"], decision, target, user["id"], reason)  # fmt: skip
    audit(conn, Actor("user", str(user["id"])), "incident.recovery_decided", "incident", incident["id"], incident["correlation_id"],
          decision=decision, target=target, reason=reason)  # fmt: skip
    return row


def resolve(ctx: Context, conn: Conn, incident: Row, actor: Actor, resolution: str) -> None:
    if incident["resolved_at"]:
        raise conflict("illegal_transition", "The incident is already closed")
    if incident["kind"] == "rollback_blocked" and not maybe(
        conn, "SELECT 1 AS x FROM recovery_decisions WHERE incident_id = %s AND decision <> 'hold'", incident["id"]
    ):
        raise conflict("recovery_decision_required", "Record a recovery decision other than hold first")
    conn.execute("UPDATE incidents SET resolved_at = now(), resolution = %s WHERE id = %s", (resolution, incident["id"]))
    audit(conn, actor, "incident.resolved", "incident", incident["id"], incident["correlation_id"], resolution=resolution)
    notify(ctx, conn, "incident.resolved", f"incident.resolved:{incident['id']}", incident["correlation_id"], service=incident["service"],
           environment=incident["environment"])  # fmt: skip


def reconcile_gitops(ctx: Context) -> int:
    """Compare Git with what OP.see last put there. Someone else's change opens one incident."""
    with ctx.tx() as conn:
        places = many(conn, "SELECT se.service_id, se.environment_id, se.gitops_path, s.slug AS service, e.slug AS environment,"
                      " (SELECT a.digest FROM deployments d JOIN artifacts a ON a.id = d.artifact_id WHERE d.service_id = se.service_id"
                      "  AND d.environment_id = se.environment_id AND d.gitops_commit IS NOT NULL ORDER BY d.started_at DESC LIMIT 1) AS digest"
                      " FROM service_environments se JOIN services s ON s.id = se.service_id JOIN environments e ON e.id = se.environment_id"
                      " WHERE s.is_active")  # fmt: skip
    opened = 0
    for place in places:
        found = ctx.gitops.read(place["gitops_path"]).digest
        if found == place["digest"]:
            continue
        with ctx.tx() as conn:
            busy = maybe(conn, "SELECT 1 AS x FROM deployments WHERE service_id = %s AND environment_id = %s AND (status IN"
                         " ('committing','syncing','verifying') OR (gitops_commit IS NOT NULL AND started_at > now() - interval '30 seconds'))",
                         place["service_id"], place["environment_id"])  # fmt: skip
            if busy:
                continue  # our own change is on its way; look again next time
            row = maybe(conn, "INSERT INTO incidents (service_id, environment_id, kind, severity, summary) VALUES (%s,%s,'unmanaged_change',"
                        "'high',%s) ON CONFLICT DO NOTHING RETURNING id", place["service_id"], place["environment_id"],
                        f"Git asks for {found or 'no image'} but OP.see last deployed {place['digest'] or 'nothing'}.")  # fmt: skip
            if row:
                opened += 1
                audit(
                    conn,
                    SYSTEM,
                    "incident.opened",
                    "incident",
                    row["id"],
                    row["id"],
                    kind="unmanaged_change",
                    found=found,
                    expected=place["digest"],
                )
                notify(ctx, conn, "incident.opened", f"incident.opened:{row['id']}", row["id"], service=place["service"],
                       environment=place["environment"], kind="unmanaged_change", severity="high",
                       review_url=f"{ctx.settings.public_url}/incidents/{row['id']}")  # fmt: skip
    return opened


# A job counts only while somebody can still finish it: it waits, or its worker has shown signs of life.
ALIVE = """(j.status = 'todo' OR (j.status = 'doing' AND EXISTS (SELECT 1 FROM procrastinate_workers w WHERE w.id = j.worker_id
  AND w.last_heartbeat > now() - interval '60 seconds')))"""
NO_JOB = f"NOT EXISTS (SELECT 1 FROM procrastinate_jobs j WHERE j.args->>%s = x.id::text AND {ALIVE})"  # noqa: S608 - constants
STUCK: tuple[tuple[str, str, str], ...] = (
    ("evaluate_deployment", "deployment_id", "SELECT id, version FROM deployments x WHERE status = 'pending_policy' AND created_at < {old}"),
    ("confirm_deployment", "deployment_id", "SELECT id, version FROM deployments x WHERE status = 'awaiting_approval' AND NOT EXISTS (SELECT 1 FROM"
     " approval_requests q WHERE q.deployment_id = x.id AND q.policy_evaluation_id = x.policy_evaluation_id AND (q.status <> 'approved' OR q.resolved_at > {old}))"),
    ("apply_gitops", "deployment_id", "SELECT id, version FROM deployments x WHERE status IN ('queued','committing') AND coalesce(started_at, created_at) < {old}"),
    ("watch_deployment", "deployment_id", "SELECT id, version FROM deployments x WHERE status IN ('syncing','verifying') AND started_at < {old}"),
    ("start_rollback", "deployment_id", "SELECT id, version FROM deployments x WHERE status = 'failed' AND kind = 'promote' AND finished_at < {old} AND NOT EXISTS"
     " (SELECT 1 FROM deployments r WHERE r.rollback_of_id = x.id) AND NOT EXISTS (SELECT 1 FROM incidents i WHERE i.deployment_id = x.id AND i.kind = 'rollback_blocked')"),
    ("collect_evidence", "release_id", "SELECT id, version FROM releases x WHERE status = 'collecting_evidence' AND updated_at < {old}"),
    ("deliver_notification", "notification_id", "SELECT id, attempts AS version FROM notifications x WHERE delivered_at IS NULL AND gave_up_at IS NULL"
     " AND created_at < {old}"),
)  # fmt: skip


def rescue_stuck(ctx: Context, after_seconds: int = 120) -> int:
    """A job can be lost with its worker. Every step is safe to repeat, so start the missing one again."""
    count = 0
    old = f"now() - make_interval(secs => {int(after_seconds)})"
    with ctx.tx() as conn:
        for task, argument, query in STUCK:
            for row in many(conn, f"{query.format(old=old)} AND {NO_JOB}", argument):
                ctx.queue.enqueue(
                    conn, task, key=f"rescue:{task}:{row['id']}:{row['version']}", delay=0, **{argument: str(row["id"])}
                )
                count += 1
        # Their work has been given to somebody else, or was only periodic.
        conn.execute(f"UPDATE procrastinate_jobs j SET status = 'failed' WHERE j.status = 'doing' AND NOT {ALIVE}")  # noqa: S608 - constants
    return count


def rescan_live(ctx: Context) -> int:
    """Daily: every running version and every possible rollback target gets a current scan."""
    from opsee.errors import TemporaryFailure
    from opsee.evidence import rescan

    with ctx.tx() as conn:
        rows = many(conn, "SELECT DISTINCT a.id FROM (SELECT d.artifact_id, row_number() OVER (PARTITION BY d.service_id, d.environment_id"
                    " ORDER BY d.finished_at DESC) AS n FROM deployments d WHERE d.status = 'succeeded') x JOIN artifacts a ON a.id = x.artifact_id"
                    " WHERE x.n <= 5")  # fmt: skip
    done = 0
    for row in rows:
        try:
            rescan(ctx, row["id"], row["id"])
            done += 1
        except TemporaryFailure:
            continue  # tomorrow again; the rollback gate refuses a scan that is too old
    return done
