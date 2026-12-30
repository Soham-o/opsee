"""What the API shows. Read-only queries, limited to the services a caller may see."""

from __future__ import annotations

import base64
import json
from typing import Any

from opsee.core import Context
from opsee.db import Conn, Row, many, maybe, one
from opsee.errors import invalid, not_found

DEPLOYMENT = """SELECT d.id, d.release_id, r.number AS release_number, s.slug AS service, e.slug AS environment, e.is_production,
  d.kind::text, d.status::text, a.digest, d.gitops_commit, d.failure_reason, d.rollback_of_id, d.rollback_target_id,
  t.digest AS rollback_target_digest, tr.number AS rollback_target_release, u.github_login AS requested_by, d.version, d.created_at,
  d.started_at, d.finished_at, d.service_id, d.policy_evaluation_id
  FROM deployments d JOIN releases r ON r.id = d.release_id JOIN services s ON s.id = d.service_id JOIN environments e ON e.id = d.environment_id
  JOIN artifacts a ON a.id = d.artifact_id LEFT JOIN users u ON u.id = d.requested_by LEFT JOIN deployments td ON td.id = d.rollback_target_id
  LEFT JOIN artifacts t ON t.id = td.artifact_id LEFT JOIN releases tr ON tr.id = td.release_id """

RELEASE = """SELECT r.id, r.number, s.slug AS service, r.status::text, r.status_reason, a.digest, a.image_repository, a.source_sha,
  s.repo_full_name AS repository, p.github_run_id, r.correlation_id, r.version, r.created_at, r.updated_at, r.service_id, r.artifact_id, r.author_github_id
  FROM releases r JOIN services s ON s.id = r.service_id JOIN artifacts a ON a.id = r.artifact_id JOIN pipeline_runs p ON p.id = a.pipeline_run_id """

APPROVAL = """SELECT q.id, q.kind::text, q.status::text, q.required_role::text, q.requested_at, q.expires_at, q.resolved_at, q.deployment_id,
  q.policy_evaluation_id, d.service_id, d.release_id, s.slug AS service, r.number AS release_number, e.slug AS environment, a.digest,
  x.decision, x.reason, x.decided_at, x.self_approval, CASE WHEN x.id IS NOT NULL THEN NOT x.self_approval END AS separation_of_duties,
  u.github_login AS decided_by, p.name || '@' || p.version AS policy
  FROM approval_requests q JOIN deployments d ON d.id = q.deployment_id JOIN services s ON s.id = d.service_id JOIN releases r ON r.id = d.release_id
  JOIN environments e ON e.id = d.environment_id JOIN artifacts a ON a.id = d.artifact_id JOIN policy_evaluations v ON v.id = q.policy_evaluation_id
  JOIN policy_versions p ON p.id = v.policy_version_id LEFT JOIN approval_decisions x ON x.approval_request_id = q.id
  LEFT JOIN users u ON u.id = x.decided_by """

INCIDENT = """SELECT i.id, i.kind, i.reason_code, i.severity, i.summary, i.opened_at, i.acknowledged_at, i.resolved_at, i.resolution, i.service_id,
  i.deployment_id, s.slug AS service, e.slug AS environment, extract(epoch FROM i.resolved_at - i.opened_at)::float AS recovery_seconds
  FROM incidents i JOIN services s ON s.id = i.service_id LEFT JOIN environments e ON e.id = i.environment_id """

OF_RELEASE = "JOIN deployments d ON d.id = i.deployment_id WHERE d.release_id = %s ORDER BY i.opened_at DESC"
INCIDENTS_OF_RELEASE = INCIDENT + OF_RELEASE

EVALUATION = """SELECT v.id, v.gate, e.slug AS environment, v.outcome::text, v.rule_results AS rules, v.engine_version, v.evaluated_at,
  p.name || '@' || p.version AS policy, coalesce((p.document->>'demonstration')::boolean, false) AS demonstration
  FROM policy_evaluations v JOIN policy_versions p ON p.id = v.policy_version_id LEFT JOIN environments e ON e.id = v.environment_id """


def page(conn: Conn, query: str, where: list[str], values: list[Any], order: str, limit: int, cursor: str | None) -> dict[str, Any]:
    """Newest first. The cursor holds the position of the last row, so new rows do not shift pages."""
    limit = max(1, min(limit, 200))
    time, key = order.split(",")
    if cursor:
        try:
            at, last = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        except (ValueError, TypeError) as error:
            raise invalid("validation_failed", "The cursor is not valid") from error
        where, values = [*where, f"({time}, {key}) < (%s::timestamptz, %s::uuid)"], [*values, str(at), str(last)]
    text = query + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {time} DESC, {key} DESC LIMIT %s"
    rows = many(conn, text, *values, limit + 1)
    more = len(rows) > limit
    rows = rows[:limit]
    name = time.split(".")[1]
    after = (
        base64.urlsafe_b64encode(json.dumps([rows[-1][name].isoformat(), str(rows[-1]["id"])]).encode()).decode() if more else None
    )
    return {"items": [public(r) for r in rows], "next_cursor": after}


def public(row: Row) -> Row:
    return {k: v for k, v in row.items() if k not in ("service_id", "artifact_id")}


def release(conn: Conn, release_id: Any) -> Row:
    row = maybe(conn, RELEASE + "WHERE r.id = %s", release_id)
    if row is None:
        raise not_found()
    return row


def deployment(conn: Conn, deployment_id: Any) -> Row:
    row = maybe(conn, DEPLOYMENT + "WHERE d.id = %s", deployment_id)
    if row is None:
        raise not_found()
    return {**row, "links": {"self": f"/api/v1/deployments/{row['id']}"}}


def deployment_detail(conn: Conn, deployment_id: Any) -> Row:
    row = deployment(conn, deployment_id)
    checks = many(conn, "SELECT check_type, passed, observed, checked_at FROM health_checks WHERE deployment_id = %s ORDER BY checked_at DESC LIMIT 50",
                  deployment_id)  # fmt: skip
    return {**row, "health_checks": checks}


def evidence(conn: Conn, artifact_id: Any) -> list[Row]:
    return many(conn, "SELECT DISTINCT ON (kind) id, kind::text, status::text, verified_by, tool_version, data_version, summary, report_sha256,"
                " collected_at FROM evidence WHERE artifact_id = %s ORDER BY kind, collected_at DESC, id", artifact_id)  # fmt: skip


def release_detail(conn: Conn, row: Row) -> Row:
    dependencies = many(conn, "SELECT s.slug AS service, (SELECT r.number FROM deployments d JOIN releases r ON r.id = d.release_id"
                        " JOIN environments e ON e.id = d.environment_id WHERE d.service_id = s.id AND e.is_production AND d.status = 'succeeded'"
                        " ORDER BY d.finished_at DESC LIMIT 1) AS production_release FROM service_dependencies x JOIN services s ON s.id = x.depends_on_id"
                        " WHERE x.service_id = %s ORDER BY 1", row["service_id"])  # fmt: skip
    return {**public(row), "evidence": evidence(conn, row["artifact_id"]),
            "evaluations": many(conn, EVALUATION + "WHERE v.release_id = %s ORDER BY v.evaluated_at DESC LIMIT 20", row["id"]),
            "deployments": [public(d) for d in many(conn, DEPLOYMENT + "WHERE d.release_id = %s ORDER BY d.created_at DESC", row["id"])],
            "approvals": [public(a) for a in many(conn, APPROVAL + "WHERE d.release_id = %s ORDER BY q.requested_at DESC", row["id"])],
            "incidents": [public(i) for i in many(conn, INCIDENTS_OF_RELEASE, row["id"])],
            "environments": many(conn, "SELECT e.slug, e.rank, e.is_production FROM service_environments x JOIN environments e ON e.id = x.environment_id"
                                 " WHERE x.service_id = %s ORDER BY e.rank", row["service_id"]),
            "dependencies": dependencies}  # fmt: skip


def timeline(conn: Conn, row: Row) -> list[Row]:
    return many(conn, "SELECT a.seq, a.occurred_at, a.actor_type, coalesce(u.github_login, t.name, a.actor_id) AS actor, a.action, a.entity_type,"
                " a.entity_id, a.data, a.hash FROM audit_events a LEFT JOIN users u ON a.actor_type = 'user' AND u.id::text = a.actor_id"
                " LEFT JOIN api_tokens t ON a.actor_type = 'token' AND t.id::text = a.actor_id WHERE a.correlation_id = %s ORDER BY a.seq",
                row["correlation_id"])  # fmt: skip


def export(conn: Conn, row: Row) -> Row:
    from opsee.evidence import replay

    detail = release_detail(conn, row)
    ids = many(conn, "SELECT id FROM policy_evaluations WHERE release_id = %s", row["id"])
    return {"format": "opsee-release-export/1", "release": detail, "timeline": timeline(conn, row),
            "audit_chain_intact": maybe(conn, "SELECT * FROM audit_verify()") is None,
            "replayed_verdicts": {str(i["id"]): replay(conn, i["id"]) for i in ids}}  # fmt: skip


def approval_detail(ctx: Context, conn: Conn, approval_id: Any) -> Row:
    """Everything somebody needs to decide responsibly, on one page."""
    row = maybe(conn, APPROVAL + "WHERE q.id = %s", approval_id)
    if row is None:
        raise not_found()
    found = release(conn, row["release_id"])
    dep = deployment(conn, row["deployment_id"])
    # What Git asks for now, even if that deployment failed and could not be rolled back.
    running = maybe(conn, "SELECT r.number, a.source_sha, a.digest, d.status::text FROM deployments d JOIN releases r ON r.id = d.release_id JOIN artifacts a"
                    " ON a.id = d.artifact_id JOIN environments e ON e.id = d.environment_id WHERE d.service_id = %s AND e.slug = %s"
                    " AND d.gitops_commit IS NOT NULL ORDER BY d.started_at DESC LIMIT 1", row["service_id"], row["environment"])  # fmt: skip
    changes = (
        f"https://github.com/{found['repository']}/compare/{running['source_sha']}...{found['source_sha']}" if running else None
    )
    return {**row, "evaluation": one(conn, EVALUATION + "WHERE v.id = %s", row["policy_evaluation_id"]), "evidence": evidence(conn, found["artifact_id"]),
            "currently_running": running, "changes_url": changes, "source_sha": found["source_sha"],
            "rollback_target": {"deployment_id": dep["rollback_target_id"], "digest": dep["rollback_target_digest"],
                                "release_number": dep["rollback_target_release"]} if dep["rollback_target_id"] else None}  # fmt: skip


def rollback_candidates(ctx: Context, conn: Conn, deployment_id: Any) -> list[Row]:
    from opsee.core import lock_deployment
    from opsee.deploy import candidates

    dep = lock_deployment(conn, deployment_id)
    return [{"deployment_id": r["id"], "release_number": r["number"], "digest": r["digest"], "finished_at": r["finished_at"],
             "outcome": v.outcome, "reasons": [x.reason for x in v.rules if x.result in ("deny", "warn")],
             "needs_new_scan": any(x.rule == "scan_age" and x.result == "deny" for x in v.rules)}
            for r, v in candidates(ctx, conn, dep, 50)]  # fmt: skip


DELIVERY = """      WITH prod AS (SELECT d.*, p.completed_at AS built_at FROM deployments d JOIN environments e ON e.id = d.environment_id AND e.is_production
                    JOIN artifacts a ON a.id = d.artifact_id JOIN pipeline_runs p ON p.id = a.pipeline_run_id
                    WHERE d.service_id = ANY(%(s)s) AND d.finished_at > now() - make_interval(days => %(d)s) AND d.gitops_commit IS NOT NULL),
           recoveries AS (SELECT extract(epoch FROM i.resolved_at - i.opened_at) AS seconds FROM incidents i JOIN environments e ON e.id = i.environment_id
                          AND e.is_production WHERE i.service_id = ANY(%(s)s) AND i.resolved_at > now() - make_interval(days => %(d)s)
                          AND i.kind IN ('deployment_failed','verification_failed','rollback_failed','rollback_blocked'))
      SELECT (SELECT count(*) FROM prod WHERE kind = 'promote') AS production_deployments,
             (SELECT count(*) FROM prod WHERE kind = 'promote' AND (status = 'failed' OR EXISTS (SELECT 1 FROM deployments x WHERE x.rollback_of_id = prod.id)))
               AS failed_changes,
             (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM finished_at - built_at)) FROM prod
               WHERE kind = 'promote' AND status = 'succeeded')::float AS median_lead_time_seconds,
             (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY seconds) FROM recoveries)::float AS median_recovery_seconds,
             (SELECT count(*) FROM recoveries) AS recoveries,
             (SELECT count(*) FROM approval_decisions x JOIN approval_requests q ON q.id = x.approval_request_id JOIN deployments d ON d.id = q.deployment_id
               WHERE d.service_id = ANY(%(s)s) AND x.self_approval AND x.decided_at > now() - make_interval(days => %(d)s)) AS self_approvals"""


def delivery(conn: Conn, services: list[Any], days: int) -> Row:
    """The four delivery metrics for production, with their raw counts so that small samples are visible."""
    found = conn.execute(DELIVERY, {"s": services, "d": days}).fetchone()
    row = found or {}
    total = row["production_deployments"]
    return {**row, "period_days": days, "deployments_per_week": round(total / days * 7, 2),
            "change_failure_rate": round(row["failed_changes"] / total, 4) if total else None}  # fmt: skip
