"""Deployments, approvals and rollbacks. Every step can be repeated after a crash."""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from psycopg import errors as pg

from opsee import telemetry
from opsee.core import SYSTEM, Actor, Context, audit, lock_deployment, lock_release, move_deployment, move_release, notify
from opsee.db import Conn, Row, many, maybe, one
from opsee.domain.policy import Facts, Verdict
from opsee.domain.states import ACTIVE_DEPLOYMENT, SUPERSEDABLE_RELEASE
from opsee.errors import Problem, TemporaryFailure, conflict, invalid, not_found
from opsee.evidence import block, judge, latest, load_policy, rescan
from opsee.incidents import open_incident

log = logging.getLogger("opsee.deploy")
ROLES = {"production_promotion": "release_manager", "high_vulnerability_risk": "security_approver"}


# --- Asking for a deployment -------------------------------------------------------------------


def request(ctx: Context, conn: Conn, release_id: Any, environment: str, actor: Actor, user_id: Any | None) -> Row:
    release = lock_release(conn, release_id)
    target = maybe(conn, "SELECT se.*, e.slug, e.rank, e.is_production FROM service_environments se JOIN environments e"
                   " ON e.id = se.environment_id WHERE se.service_id = %s AND e.slug = %s", release["service_id"], environment)  # fmt: skip
    if target is None:
        raise invalid("validation_failed", "This service has no such environment")
    if release["status"] not in ("eligible", "promoting"):
        raise conflict("illegal_transition", f"A release that is {release['status']} cannot be deployed")
    previous = _previous(conn, release, target["rank"])
    if previous and not previous["verified"]:
        raise invalid("promotion_order", f"This release has not succeeded in {previous['slug']} yet")
    try:
        with conn.transaction():
            row = one(conn, "INSERT INTO deployments (release_id, artifact_id, service_id, environment_id, requested_by, rollback_target_id)"
                      " VALUES (%s,%s,%s,%s,%s,%s) RETURNING id", release["id"], release["artifact_id"], release["service_id"],
                      target["environment_id"], user_id, None)  # fmt: skip
    except pg.UniqueViolation as error:
        raise conflict("deployment_in_progress", f"Another deployment to {environment} is still running") from error
    if release["status"] == "eligible":
        move_release(conn, release, "promoting", actor)
    audit(
        conn,
        actor,
        "deployment.requested",
        "deployment",
        row["id"],
        release["correlation_id"],
        environment=environment,
        kind="promote",
    )
    ctx.queue.enqueue(conn, "evaluate_deployment", key=f"evaluate:{row['id']}", deployment_id=str(row["id"]))
    return lock_deployment(conn, row["id"])


def _previous(conn: Conn, release: Row, rank: int) -> Row | None:
    """The environment before this one, and whether the same digest is verified there."""
    return maybe(conn, "SELECT e.slug, EXISTS (SELECT 1 FROM deployments d WHERE d.artifact_id = %s AND d.service_id = se.service_id"
                 " AND d.environment_id = e.id AND d.status = 'succeeded') AS verified FROM service_environments se"
                 " JOIN environments e ON e.id = se.environment_id WHERE se.service_id = %s AND e.rank < %s ORDER BY e.rank DESC LIMIT 1",
                 release["artifact_id"], release["service_id"], rank)  # fmt: skip


def auto_promote(ctx: Context, release_id: str, environment: str) -> str:
    with ctx.tx() as conn:
        try:
            request(ctx, conn, release_id, environment, SYSTEM, None)
        except Problem as problem:
            return problem.code  # a person can still start it; nothing is lost
    return "requested"


# --- The gate before a deployment ---------------------------------------------------------------


def _is_old(ctx: Context, conn: Conn, dep: Row, artifact_id: Any) -> bool:
    policy = load_policy(conn, dep["policy_version_id"], ctx.settings.demo_mode).release_policy
    scan = latest(conn, artifact_id).get("vulnerability_scan")
    return (
        scan is None or scan.status != "verified" or ctx.now() - scan.collected_at > dt.timedelta(hours=policy.max_scan_age_hours)
    )


def evaluate_deployment(ctx: Context, deployment_id: str, *, before_commit: bool = False) -> str:
    """Judge a deployment. Runs when it is requested, and again after the last approval."""
    with ctx.tx() as conn:
        dep = lock_deployment(conn, deployment_id)
        expected = "awaiting_approval" if before_commit else "pending_policy"
        if dep["status"] != expected:
            return "nothing to do"
        old = _is_old(ctx, conn, dep, dep["artifact_id"])
    # Production and rollbacks always get a new scan right before the change.
    if old or before_commit or dep["kind"] == "rollback":
        try:
            rescan(ctx, dep["artifact_id"], dep["correlation_id"])
        except TemporaryFailure as error:
            if (again := _scan_failed(ctx, deployment_id, error, old)) is not None:
                return again
    with ctx.tx() as conn:
        dep = lock_deployment(conn, deployment_id)
        if dep["status"] != expected:
            return "nothing to do"
        if dep["kind"] == "rollback":
            return _judge_rollback(ctx, conn, dep)
        if before_commit:
            return _judge_again(ctx, conn, dep)
        return _judge_promotion(ctx, conn, dep)


def _scan_failed(ctx: Context, deployment_id: str, error: TemporaryFailure, old: bool) -> str | None:
    """None means: go on, the stored scan is still recent enough. An old scan is refused by the engine."""
    with ctx.tx() as conn:
        dep = lock_deployment(conn, deployment_id)
        tries = dep["evidence_retry"] + 1
        if tries >= ctx.settings.evidence_attempts:
            return None
        conn.execute("UPDATE deployments SET evidence_retry = %s WHERE id = %s", (tries, deployment_id))
        task = "evaluate_deployment" if dep["status"] == "pending_policy" else "confirm_deployment"
        ctx.queue.enqueue(
            conn, task, key=f"scan-retry:{deployment_id}:{tries}", delay=min(10 * 2**tries, 120), deployment_id=deployment_id
        )
        audit(
            conn,
            SYSTEM,
            "evidence.unavailable",
            "deployment",
            dep["id"],
            dep["correlation_id"],
            error=str(error)[:200],
            old_scan=old,
        )
        return "will retry"


def _facts(conn: Conn, dep: Row, **more: Any) -> Facts:
    release = one(conn, "SELECT * FROM releases WHERE id = %s", dep["release_id"])
    previous = _previous(conn, release, dep["rank"])
    return Facts(latest(conn, dep["artifact_id"]), is_production=dep["is_production"],
                 previous_environment=previous["slug"] if previous else None,
                 previous_verified=bool(previous and previous["verified"]), **more)  # fmt: skip


def _judge_promotion(ctx: Context, conn: Conn, dep: Row) -> str:
    target = choose_rollback_target(ctx, conn, dep)
    release = one(conn, "SELECT * FROM releases WHERE id = %s", dep["release_id"])
    evaluation, verdict = judge(ctx, conn, release, dep["policy_version_id"], "deploy", _facts(conn, dep), dep["environment_id"])
    conn.execute(
        "UPDATE deployments SET policy_evaluation_id = %s, rollback_target_id = %s WHERE id = %s", (evaluation, target, dep["id"])
    )
    if verdict.outcome == "deny":
        return _refuse(ctx, conn, dep, release, verdict)
    if verdict.outcome == "require_approval":
        _ask(ctx, conn, dep, evaluation, verdict)
        move_deployment(conn, dep, "awaiting_approval")
        return "awaiting approval"
    return _queue(ctx, conn, dep)


def _refuse(ctx: Context, conn: Conn, dep: Row, release: Row, verdict: Verdict) -> str:
    move_deployment(conn, dep, "rejected", reason=verdict.reasons("deny"))
    if any(r.result == "deny" and r.rule != "previous_environment" for r in verdict.rules):
        block(ctx, conn, release, dep["service"], verdict)
    return "refused"


def _ask(ctx: Context, conn: Conn, dep: Row, evaluation: Any, verdict: Verdict) -> None:
    hours = load_policy(conn, dep["policy_version_id"], ctx.settings.demo_mode).release_policy.approval_ttl_hours
    for kind in verdict.approvals:
        row = one(conn, "INSERT INTO approval_requests (deployment_id, artifact_id, policy_evaluation_id, kind, required_role, expires_at)"
                  " VALUES (%s,%s,%s,%s,%s, now() + make_interval(hours => %s)) RETURNING id, expires_at", dep["id"], dep["artifact_id"],
                  evaluation, kind, ROLES[kind], hours)  # fmt: skip
        audit(conn, SYSTEM, "approval.requested", "approval", row["id"], dep["correlation_id"], kind=kind, deployment=dep["id"])
        notify(ctx, conn, "approval.requested", f"approval.requested:{row['id']}", dep["correlation_id"], service=dep["service"],
               release_number=dep["number"], environment=dep["environment"], approval_kind=kind, expires_at=row["expires_at"],
               review_url=f"{ctx.settings.public_url}/approvals/{row['id']}")  # fmt: skip


def _judge_again(ctx: Context, conn: Conn, dep: Row) -> str:
    """After the last approval: is this still what the approver saw?"""
    release = one(conn, "SELECT * FROM releases WHERE id = %s", dep["release_id"])
    before = one(
        conn, "SELECT input_snapshot->>'fingerprint' AS f FROM policy_evaluations WHERE id = %s", dep["policy_evaluation_id"]
    )["f"]
    evaluation, verdict = judge(ctx, conn, release, dep["policy_version_id"], "deploy", _facts(conn, dep), dep["environment_id"])
    if verdict.outcome != "deny" and verdict.fingerprint == before:
        return _queue(ctx, conn, dep)
    _close_approvals(conn, dep, "invalidated", "the policy result changed after it was approved")
    if verdict.outcome == "deny":
        return _refuse(ctx, conn, dep, release, verdict)
    conn.execute("UPDATE deployments SET policy_evaluation_id = %s WHERE id = %s", (evaluation, dep["id"]))
    _ask(ctx, conn, dep, evaluation, verdict)
    return "approval invalidated"


def _queue(ctx: Context, conn: Conn, dep: Row) -> str:
    move_deployment(conn, dep, "queued")
    ctx.queue.enqueue(conn, "apply_gitops", key=f"apply:{dep['id']}", deployment_id=str(dep["id"]))
    return "queued"


def _close_approvals(conn: Conn, dep: Row, status: str, reason: str) -> None:
    for row in many(conn, "UPDATE approval_requests SET status = %s::approval_status, resolved_at = coalesce(resolved_at, now())"
                    " WHERE deployment_id = %s AND (status = 'pending' OR (status = 'approved' AND %s IN ('expired','invalidated')))"
                    " RETURNING id", status, dep["id"], status):  # fmt: skip
        audit(conn, SYSTEM, f"approval.{status}", "approval", row["id"], dep["correlation_id"], reason=reason)


# --- Approvals ----------------------------------------------------------------------------------


def decide(ctx: Context, conn: Conn, approval_id: Any, user: Row, decision: str, reason: str, digest: str, evaluation: Any) -> Row:
    found = maybe(conn, "SELECT deployment_id FROM approval_requests WHERE id = %s", approval_id)
    if found is None:
        raise not_found()
    dep = lock_deployment(conn, found["deployment_id"])
    approval = one(conn, "SELECT *, expires_at <= now() AS over FROM approval_requests WHERE id = %s FOR UPDATE", approval_id)
    actor = Actor("user", str(user["id"]))
    if approval["status"] != "pending" or approval["over"]:
        raise conflict("approval_closed", "This approval is already closed or has expired")
    if digest != dep["digest"] or str(evaluation) != str(approval["policy_evaluation_id"]):
        raise conflict(
            "approval_stale", "The approval no longer matches the current policy evaluation", "Reload the page and review it again."
        )
    author = one(conn, "SELECT author_github_id FROM releases WHERE id = %s", dep["release_id"])["author_github_id"]
    own = decision == "approve" and (dep["requested_by"] == user["id"] or author == user["github_user_id"])
    policy = load_policy(conn, dep["policy_version_id"], ctx.settings.demo_mode)
    if own and not policy.release_policy.allow_self_approval:
        raise Problem(403, "self_approval_not_allowed", "You wrote this change or requested this deployment")
    row = one(conn, "INSERT INTO approval_decisions (approval_request_id, decided_by, decision, reason) VALUES (%s,%s,%s,%s)"
              " RETURNING self_approval, decided_at", approval_id, user["id"], decision, reason)  # fmt: skip
    status = "approved" if decision == "approve" else "rejected"
    conn.execute(
        "UPDATE approval_requests SET status = %s::approval_status, resolved_at = now() WHERE id = %s", (status, approval_id)
    )
    action = "approval.self_approved" if row["self_approval"] else f"approval.{status}"
    audit(conn, actor, action, "approval", approval_id, dep["correlation_id"], kind=approval["kind"], reason=reason, digest=digest,
          self_approval=row["self_approval"], separation_of_duties=not row["self_approval"], deployment=dep["id"])  # fmt: skip
    notify(ctx, conn, "approval.decided", f"approval.decided:{approval_id}", dep["correlation_id"], service=dep["service"],
           release_number=dep["number"], environment=dep["environment"], approval_kind=approval["kind"], decision=decision,
           self_approval=row["self_approval"])  # fmt: skip
    if decision == "reject":
        _close_approvals(conn, dep, "invalidated", "another approval of this deployment was rejected")
        move_deployment(conn, dep, "rejected", actor, reason=f"{approval['kind']} was rejected")
    elif not maybe(conn, "SELECT 1 AS x FROM approval_requests WHERE deployment_id = %s AND policy_evaluation_id = %s AND status <> 'approved'",
                   dep["id"], approval["policy_evaluation_id"]):  # fmt: skip
        ctx.queue.enqueue(conn, "confirm_deployment", key=f"confirm:{dep['id']}:{approval_id}", deployment_id=str(dep["id"]))
    return row


def expire_approvals(ctx: Context) -> int:
    with ctx.tx() as conn:
        due = many(conn, "SELECT DISTINCT a.deployment_id FROM approval_requests a JOIN deployments d ON d.id = a.deployment_id"
                   " WHERE a.expires_at <= now() AND a.status IN ('pending','approved') AND d.status = 'awaiting_approval'"
                   " AND a.policy_evaluation_id = d.policy_evaluation_id")  # fmt: skip
    for item in due:
        with ctx.tx() as conn:
            dep = lock_deployment(conn, item["deployment_id"])
            if dep["status"] != "awaiting_approval":
                continue
            _close_approvals(conn, dep, "expired", "nobody decided in time")
            move_deployment(conn, dep, "expired", reason="the approval expired")
            notify(ctx, conn, "approval.expired", f"approval.expired:{dep['id']}", dep["correlation_id"], service=dep["service"],
                   release_number=dep["number"], environment=dep["environment"])  # fmt: skip
    return len(due)


def cancel(conn: Conn, dep: Row, actor: Actor, reason: str) -> None:
    _close_approvals(conn, dep, "invalidated", "the deployment was cancelled")
    move_deployment(conn, dep, "cancelled", actor, reason=reason)


# --- Doing it: commit, sync, verify --------------------------------------------------------------


def commit_message(conn: Conn, dep: Row) -> str:
    head = maybe(conn, "SELECT hash FROM audit_events ORDER BY seq DESC LIMIT 1")
    verb = "Roll back" if dep["kind"] == "rollback" else "Deploy"
    return (f"{verb} {dep['service']} release {dep['number']} in {dep['environment']}\n\nOpsee-Deployment-Id: {dep['id']}\n"
            f"Opsee-Correlation-Id: {dep['correlation_id']}\nOpsee-Audit-Head: {head['hash'] if head else 'none'}\n")  # fmt: skip


def apply_gitops(ctx: Context, deployment_id: str) -> str:
    with ctx.tx() as conn:
        dep = lock_deployment(conn, deployment_id)
        if dep["status"] == "queued":
            conn.execute("UPDATE deployments SET started_at = now() WHERE id = %s", (deployment_id,))
            move_deployment(conn, dep, "committing")
        elif dep["status"] != "committing":
            return "nothing to do"
        message = commit_message(conn, dep)
    # A crash after the commit but before it is recorded: the trailer finds it again.
    commit = ctx.gitops.find_commit(dep["gitops_path"], str(dep["id"]))
    adopted = commit is not None
    if commit is None:
        commit = ctx.gitops.write_digest(dep["gitops_path"], dep["image_repository"], dep["digest"], message)
    with ctx.tx() as conn:
        dep = lock_deployment(conn, deployment_id)
        if dep["status"] != "committing":
            return "nothing to do"
        conn.execute("UPDATE deployments SET gitops_commit = %s, sync_deadline = now() + make_interval(secs => %s) WHERE id = %s",
                     (commit, ctx.settings.sync_timeout_seconds, deployment_id))  # fmt: skip
        move_deployment(conn, dep, "syncing", commit=commit, adopted=adopted)
        ctx.queue.enqueue(conn, "watch_deployment", key=f"watch:{deployment_id}", deployment_id=deployment_id)
    return "adopted" if adopted else "committed"


def watch(ctx: Context, deployment_id: str) -> str:
    """One look at a running deployment. Schedules the next look until there is a result."""
    with ctx.tx() as conn:
        dep = lock_deployment(conn, deployment_id)
    if dep["status"] not in ("syncing", "verifying"):
        return "nothing to do"
    problem: str | None = None
    probes: list[Any] = []
    try:
        state = ctx.argo.state(dep["argocd_app"])
        running = f"{dep['image_repository']}@{dep['digest']}" in state.images
        others = [i for i in state.images if i.startswith(dep["image_repository"]) and not i.endswith(dep["digest"])]
        healthy = state.synced and state.health == "Healthy" and running and not others
        if dep["status"] == "syncing":
            probes = [] if not healthy else [("argocd_health", True, {"health": state.health, "revision": state.revision})]
        else:
            probes = [("argocd_health", state.synced and state.health in ("Healthy", "Progressing"), {"health": state.health}),
                      ("running_digest", running and not others, {"images": list(state.images)})]  # fmt: skip
            probe = ctx.health.check(dep["health_url"])
            probes.append((probe.check_type, probe.passed, probe.observed))
            failed = [name for name, ok, _ in probes if not ok]
            if not failed:  # a clear failure is acted on even when Prometheus cannot answer
                found = ctx.metrics.check(dep["service"], dep["environment"], dep["digest"], dep["healthy_since"])
                probes += [(p.check_type, p.passed, p.observed) for p in found]
                failed = [p.check_type for p in found if not p.passed]
            problem = f"failed checks: {', '.join(failed)}" if failed else None
    except TemporaryFailure as error:
        # Unknown is not healthy. Without probes nothing can succeed, and the deadline decides.
        healthy, problem, probes = False, None, []
        log.warning("could not look at %s: %s", dep["argocd_app"], error)
    with ctx.tx() as conn:
        return _record_look(ctx, conn, deployment_id, dep["status"], healthy, problem, probes)


def _record_look(
    ctx: Context, conn: Conn, deployment_id: str, seen: str, healthy: bool, problem: str | None, probes: list[Any]
) -> str:
    dep = lock_deployment(conn, deployment_id)
    if dep["status"] != seen:
        return "nothing to do"
    from psycopg.types.json import Jsonb

    for name, passed, observed in probes:
        conn.execute("INSERT INTO health_checks (deployment_id, check_type, passed, observed) VALUES (%s,%s,%s,%s)",
                     (deployment_id, name, passed, Jsonb(observed)))  # fmt: skip
    now = ctx.now()
    if seen == "syncing" and healthy:
        conn.execute("UPDATE deployments SET healthy_since = now() WHERE id = %s", (deployment_id,))
        move_deployment(conn, dep, "verifying")
    elif problem:
        _fail(ctx, conn, dep, problem, "verification_failed")
        return "failed"
    elif now > dep["sync_deadline"] and (seen == "syncing" or not probes):
        _fail(
            ctx, conn, dep, "it did not become healthy in time", "deployment_failed" if seen == "syncing" else "verification_failed"
        )
        return "failed"
    elif seen == "verifying" and probes and now >= dep["healthy_since"] + dt.timedelta(seconds=ctx.settings.health_window_seconds):
        _succeed(ctx, conn, dep)
        return "succeeded"
    ctx.queue.enqueue(
        conn, "watch_deployment", key=f"watch:{deployment_id}", delay=ctx.settings.poll_seconds, deployment_id=deployment_id
    )
    return "watching"


def _observe_duration(conn: Conn, dep: Row) -> None:
    telemetry.DEPLOYMENT_SECONDS.labels(dep["environment"], dep["kind"]).observe(
        float(one(conn, "SELECT extract(epoch FROM now() - created_at) AS s FROM deployments WHERE id = %s", dep["id"])["s"]))  # fmt: skip


def _succeed(ctx: Context, conn: Conn, dep: Row) -> None:
    move_deployment(conn, dep, "succeeded")
    _observe_duration(conn, dep)
    notify(ctx, conn, "deployment.succeeded", f"deployment.succeeded:{dep['id']}", dep["correlation_id"], service=dep["service"],
           release_number=dep["number"], environment=dep["environment"], kind=dep["kind"])  # fmt: skip
    if dep["is_production"]:
        if dep["kind"] == "rollback":
            undone = one(
                conn,
                "SELECT r.* FROM deployments d JOIN releases r ON r.id = d.release_id WHERE d.id = %s FOR UPDATE OF r",
                dep["rollback_of_id"],
            )
            if undone["status"] == "released":
                move_release(conn, undone, "rolled_back", reason=f"replaced by release {dep['number']}")
        release = lock_release(conn, dep["release_id"])
        if release["status"] in ("promoting", "superseded"):
            move_release(conn, release, "released")
        if dep["kind"] == "promote":
            older = many(conn, "SELECT r.* FROM releases r WHERE r.service_id = %s AND r.number < %s AND r.status = ANY(%s::release_status[])"
                         " AND NOT EXISTS (SELECT 1 FROM deployments d WHERE d.release_id = r.id AND d.status = ANY(%s::deployment_status[]))"
                         " ORDER BY r.number FOR UPDATE", dep["service_id"], dep["number"], list(SUPERSEDABLE_RELEASE),
                         list(ACTIVE_DEPLOYMENT))  # fmt: skip
            for old in older:
                move_release(conn, old, "superseded", reason=f"release {dep['number']} reached production")
    if dep["kind"] == "rollback":
        for row in many(conn, "UPDATE incidents SET resolved_at = now(), resolution = 'the previous version was restored' WHERE deployment_id = %s"
                        " AND resolved_at IS NULL AND kind IN ('deployment_failed','verification_failed') RETURNING id, severity",
                        dep["rollback_of_id"]):  # fmt: skip
            audit(conn, SYSTEM, "incident.resolved", "incident", row["id"], dep["correlation_id"], by="automatic rollback")
            notify(
                ctx,
                conn,
                "incident.resolved",
                f"incident.resolved:{row['id']}",
                dep["correlation_id"],
                service=dep["service"],
                environment=dep["environment"],
            )


def _fail(ctx: Context, conn: Conn, dep: Row, reason: str, incident: str) -> None:
    move_deployment(conn, dep, "failed", reason=reason)
    _observe_duration(conn, dep)
    notify(ctx, conn, "deployment.failed", f"deployment.failed:{dep['id']}", dep["correlation_id"], service=dep["service"],
           release_number=dep["number"], environment=dep["environment"], kind=dep["kind"])  # fmt: skip
    if dep["kind"] == "rollback":  # no further automatic action: a person has to look
        open_incident(
            ctx, conn, dep, "rollback_failed", "critical", f"The rollback failed: {reason}. OP.see will not try anything else."
        )
        return
    release = lock_release(conn, dep["release_id"])
    if release["status"] == "promoting":
        move_release(conn, release, "halted", reason=f"{dep['environment']}: {reason}")
    open_incident(
        ctx, conn, dep, incident, "high" if dep["is_production"] else "medium", f"Release {dep['number']} failed: {reason}"
    )
    ctx.queue.enqueue(conn, "start_rollback", key=f"rollback:{dep['id']}", deployment_id=str(dep["id"]))


# --- Rollback -----------------------------------------------------------------------------------


def candidates(ctx: Context, conn: Conn, dep: Row, limit: int = 10) -> list[tuple[Row, Verdict]]:
    """Earlier successes of the same service and environment with another digest, newest first, each judged."""
    from opsee.domain.policy import evaluate

    policy = load_policy(conn, dep["policy_version_id"], ctx.settings.demo_mode)
    rows = many(conn, "SELECT * FROM (SELECT DISTINCT ON (d.artifact_id) d.id, d.release_id, d.artifact_id, d.finished_at, r.number, a.digest"
                " FROM deployments d JOIN releases r ON r.id = d.release_id JOIN artifacts a ON a.id = d.artifact_id"
                " WHERE d.service_id = %s AND d.environment_id = %s AND d.status = 'succeeded' AND d.artifact_id <> %s"
                " ORDER BY d.artifact_id, d.finished_at DESC) x ORDER BY finished_at DESC LIMIT %s",
                dep["service_id"], dep["environment_id"], dep["artifact_id"], limit)  # fmt: skip
    return [
        (r, evaluate(policy, "rollback", Facts(latest(conn, r["artifact_id"]), target_succeeded=True), ctx.now())) for r in rows
    ]


def choose_rollback_target(ctx: Context, conn: Conn, dep: Row) -> Any | None:
    return next((row["id"] for row, verdict in candidates(ctx, conn, dep) if verdict.outcome == "allow"), None)


def _insert_rollback(ctx: Context, conn: Conn, dep: Row, target: Row, actor: Actor, user_id: Any | None, reason: str) -> Any:
    try:
        with conn.transaction():
            row = one(conn, "INSERT INTO deployments (release_id, artifact_id, service_id, environment_id, kind, rollback_of_id, rollback_target_id,"
                      " requested_by) VALUES (%s,%s,%s,%s,'rollback',%s,%s,%s) RETURNING id", target["release_id"], target["artifact_id"],
                      dep["service_id"], dep["environment_id"], dep["id"], target["id"], user_id)  # fmt: skip
    except pg.UniqueViolation as error:
        raise conflict("deployment_in_progress", "Another deployment to this environment is still running") from error
    audit(conn, actor, "deployment.requested", "deployment", row["id"], dep["correlation_id"], environment=dep["environment"],
          kind="rollback", rollback_of=dep["id"], target=target["id"], reason=reason)  # fmt: skip
    ctx.queue.enqueue(conn, "evaluate_deployment", key=f"evaluate:{row['id']}", deployment_id=str(row["id"]))
    return row["id"]


def start_rollback(ctx: Context, deployment_id: str) -> str:
    """After a failure: go back to the target that the approver saw, or explain why that is not possible."""
    with ctx.tx() as conn:
        dep = lock_deployment(conn, deployment_id)
        if dep["status"] != "failed" or maybe(conn, "SELECT 1 AS x FROM deployments WHERE rollback_of_id = %s", dep["id"]):
            return "nothing to do"
        if dep["rollback_target_id"] is None:
            open_incident(
                ctx,
                conn,
                dep,
                "rollback_blocked",
                "critical",
                "There is no earlier version that OP.see may return to.",
                "no_known_good",
            )
            return "no target"
        target = one(conn, "SELECT id, release_id, artifact_id FROM deployments WHERE id = %s", dep["rollback_target_id"])
        _insert_rollback(ctx, conn, dep, target, SYSTEM, None, "automatic, after a failed verification")
        return "rollback requested"


def request_rollback(ctx: Context, conn: Conn, dep: Row, target_id: Any | None, user: Row, reason: str) -> Any:
    """A release manager asks for a rollback. The same gate applies, and it answers at once if it can."""
    options = candidates(ctx, conn, dep, limit=50)
    if dep["status"] not in ("succeeded", "failed"):
        raise conflict("illegal_transition", "Only a finished deployment can be rolled back")
    latest_done = one(conn, "SELECT id FROM deployments WHERE service_id = %s AND environment_id = %s AND status IN ('succeeded','failed')"
                      " AND gitops_commit IS NOT NULL ORDER BY finished_at DESC LIMIT 1", dep["service_id"], dep["environment_id"])  # fmt: skip
    if latest_done["id"] != dep["id"]:
        raise conflict("illegal_transition", "Only the newest deployment of an environment can be rolled back")
    chosen = next(((r, v) for r, v in options if (str(r["id"]) == str(target_id) if target_id else v.outcome == "allow")), None)
    if chosen is None:
        raise conflict("rollback_blocked", "There is no earlier version that can be restored")
    row, verdict = chosen
    denied = [r for r in verdict.rules if r.result == "deny" and r.rule != "scan_age"]
    if denied:
        raise conflict("rollback_blocked", "That version may not be restored", "; ".join(r.reason for r in denied))
    return _insert_rollback(ctx, conn, dep, row, Actor("user", str(user["id"])), user["id"], reason)


def _judge_rollback(ctx: Context, conn: Conn, dep: Row) -> str:
    release = one(conn, "SELECT * FROM releases WHERE id = %s", dep["release_id"])
    facts = Facts(latest(conn, dep["artifact_id"]), is_production=dep["is_production"], target_succeeded=True)
    evaluation, verdict = judge(ctx, conn, release, dep["policy_version_id"], "rollback", facts, dep["environment_id"])
    conn.execute("UPDATE deployments SET policy_evaluation_id = %s WHERE id = %s", (evaluation, dep["id"]))
    if verdict.outcome == "allow":
        return _queue(ctx, conn, dep)
    reason = verdict.reasons("deny")
    move_deployment(conn, dep, "rejected", reason=reason)
    failed = lock_deployment(conn, dep["rollback_of_id"])
    rules = {r.rule for r in verdict.rules if r.result == "deny"}
    code = "critical_vulnerability" if "critical_vulnerabilities" in rules and "scan_age" not in rules else "scan_unavailable"
    open_incident(
        ctx,
        conn,
        failed,
        "rollback_blocked",
        "critical",
        f"The rollback was refused: {reason}. The environment was left as it is.",
        code,
    )
    return "refused"
