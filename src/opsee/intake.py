"""From a GitHub run to a release. Webhooks and the reconciler both end up in `ingest_run`."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from psycopg.types.json import Jsonb

from opsee import telemetry
from opsee.core import SYSTEM, Context, audit, notify
from opsee.db import many, maybe, one
from opsee.ports import Run

USED_EVENTS = {"reader": {"workflow_run", "workflow_job", "pull_request", "ping"}, "deployer": {"push", "ping"}}
CATEGORIES = (("lint", "code quality"), ("type", "code quality"), ("test", "tests"), ("scan", "security policy"),
              ("polic", "security policy"), ("sign", "publishing"), ("publish", "publishing"), ("push", "publishing"),
              ("build", "image build"), ("start", "image start-up"), ("install", "dependencies"))  # fmt: skip


def accept_webhook(ctx: Context, app: str, delivery_id: str, event: str, body: bytes) -> str:
    """Store the delivery and queue work in one transaction. The signature is already checked."""
    payload: dict[str, Any] = json.loads(body)
    action = str(payload.get("action", ""))[:50] or None
    repository = (payload.get("repository") or {}).get("id")
    used = event in USED_EVENTS[app] and event not in ("ping", "pull_request")
    with ctx.tx() as conn:
        row = maybe(conn, "INSERT INTO webhook_deliveries (delivery_id, event, action, github_repo_id, payload_sha256, payload,"
                    " processed_at, outcome) VALUES (%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN NULL ELSE now() END,"
                    " CASE WHEN %s THEN NULL ELSE 'ignored' END) ON CONFLICT (delivery_id) DO NOTHING RETURNING delivery_id",
                    delivery_id, event, action, repository, hashlib.sha256(body).hexdigest(), Jsonb(payload), used, used)  # fmt: skip
        if row is None:
            return "duplicate"
        if not used:
            return "ignored"
        run = payload.get("workflow_run") or {}
        run_id = run.get("id") or (payload.get("workflow_job") or {}).get("run_id")
        if app == "deployer":
            ctx.queue.enqueue(conn, "reconcile_gitops", key="reconcile_gitops")
        elif isinstance(run_id, int) and isinstance(repository, int):
            ctx.queue.enqueue(conn, "ingest_run", key=f"ingest:{run_id}", repository_id=repository, run_id=run_id)
        conn.execute(
            "UPDATE webhook_deliveries SET processed_at = now(), outcome = 'processed' WHERE delivery_id = %s", (delivery_id,)
        )
    return "accepted"


def explain_failure(run: Run) -> str | None:
    """Rules, not guesses: which job, which step, which tests, and what kind of problem."""
    if run.conclusion in (None, "success", "skipped"):
        return None
    failed = [j for j in run.jobs if j.conclusion not in (None, "success", "skipped")]
    if not failed:
        return f"The run ended as {run.conclusion} before any job failed."
    job = failed[0]
    text = f"{job.failed_step or ''} {job.name}".lower()
    category = next((name for word, name in CATEGORIES if word in text), "other")
    parts = [f"Job “{job.name}” ended as {job.conclusion}"]
    if job.failed_step:
        parts.append(f"at step “{job.failed_step}”")
    summary = " ".join(parts) + f". Category: {category}."
    if run.failed_tests:
        shown = ", ".join(run.failed_tests[:10])
        summary += f" Failed tests: {shown}" + (f" and {len(run.failed_tests) - 10} more." if len(run.failed_tests) > 10 else ".")
    return summary


def ingest_run(ctx: Context, repository_id: int, run_id: int) -> str:
    with ctx.tx() as conn:
        service = maybe(conn, "SELECT * FROM services WHERE github_repo_id = %s AND is_active", repository_id)
    if service is None:
        return "repository is not registered"
    run = ctx.github.run(service["repo_full_name"], run_id)
    if run.repository_id != repository_id or run.id != run_id:
        return "GitHub answered with a different run"

    signer = service["trusted_workflow"]
    trusted = any(path == signer for path, _ in run.called_workflows)
    wanted = (run.status == "completed" and run.conclusion == "success" and run.event == "push"
              and run.head_branch == service["release_branch"] and trusted)  # fmt: skip
    digest = ctx.registry.digest(service["image_repository"], f"sha-{run.head_sha}") if wanted else None

    with ctx.tx() as conn:
        failure = explain_failure(run)
        stored = one(conn, "INSERT INTO pipeline_runs (service_id, github_run_id, run_attempt, workflow_path, event, head_branch,"
                     " head_sha, pull_request, actor_github_id, status, conclusion, failure_summary, started_at, completed_at)"
                     " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (github_run_id, run_attempt) DO UPDATE SET"
                     " status = EXCLUDED.status, conclusion = EXCLUDED.conclusion, failure_summary = EXCLUDED.failure_summary,"
                     " completed_at = EXCLUDED.completed_at RETURNING id",
                     service["id"], run.id, run.attempt, run.workflow_path, run.event, run.head_branch, run.head_sha, run.pull_request,
                     run.author_id, run.status, run.conclusion, failure, run.started_at, run.completed_at)  # fmt: skip
        for job in run.jobs:
            conn.execute("INSERT INTO pipeline_jobs (pipeline_run_id, github_job_id, name, conclusion, failed_step, started_at, completed_at)"
                         " VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (github_job_id) DO UPDATE SET conclusion = EXCLUDED.conclusion,"
                         " failed_step = EXCLUDED.failed_step, completed_at = EXCLUDED.completed_at",
                         (stored["id"], job.id, job.name, job.conclusion, job.failed_step, job.started_at, job.completed_at))  # fmt: skip
        if failure and run.head_branch == service["release_branch"] and run.event == "push":
            notify(ctx, conn, "pipeline.failed", f"pipeline.failed:{run.id}:{run.attempt}", stored["id"],
                   service=service["slug"], run_id=run.id, summary=failure.split(" Failed tests:")[0])  # fmt: skip
        if not wanted:
            return "recorded"
        if digest is None:
            return "the run succeeded but published no image"
        return _create_release(ctx, conn, service, stored["id"], run, digest)


def _create_release(ctx: Context, conn: Any, service: Any, pipeline_id: Any, run: Run, digest: str) -> str:
    conn.execute("SELECT 1 FROM services WHERE id = %s FOR UPDATE", (service["id"],))  # numbers without gaps or races
    existing = maybe(conn, "SELECT id, service_id, source_sha FROM artifacts WHERE digest = %s", digest)
    if existing and (existing["service_id"] != service["id"]):
        return "the digest belongs to another service"
    artifact = existing or one(conn, "INSERT INTO artifacts (service_id, pipeline_run_id, image_repository, digest, source_sha)"
                               " VALUES (%s,%s,%s,%s,%s) RETURNING id", service["id"], pipeline_id, service["image_repository"],
                               digest, run.head_sha)  # fmt: skip
    release = maybe(conn, "INSERT INTO releases (service_id, artifact_id, number, author_github_id)"
                    " SELECT %s, %s, coalesce(max(number), 0) + 1, %s FROM releases WHERE service_id = %s"
                    " ON CONFLICT (service_id, artifact_id) DO NOTHING RETURNING *",
                    service["id"], artifact["id"], run.author_id, service["id"])  # fmt: skip
    if release is None:
        return "release exists"
    audit(conn, SYSTEM, "release.created", "release", release["id"], release["correlation_id"], service=service["slug"],
          number=release["number"], digest=digest, source=run.head_sha, run=run.id)  # fmt: skip
    telemetry.RELEASES.labels("collecting_evidence").inc()
    ctx.queue.enqueue(conn, "collect_evidence", key=f"evidence:{release['id']}", release_id=str(release["id"]))
    return "release created"


def reconcile_github(ctx: Context) -> int:
    """Find runs that no webhook announced. Uses the same path, so finding a run twice is harmless."""
    with ctx.tx() as conn:
        services = many(conn, "SELECT s.github_repo_id, s.repo_full_name, c.cursor FROM services s"
                        " LEFT JOIN sync_cursors c ON c.name = 'runs:' || s.github_repo_id WHERE s.is_active")  # fmt: skip
    found = 0
    for service in services:
        runs, cursor = ctx.github.runs_since(service["repo_full_name"], service["cursor"])
        with ctx.tx() as conn:
            for run_id in runs:
                known = maybe(conn, "SELECT 1 AS x FROM pipeline_runs WHERE github_run_id = %s AND status = 'completed'", run_id)
                if not known:
                    found += 1
                    ctx.queue.enqueue(
                        conn, "ingest_run", key=f"ingest:{run_id}", repository_id=service["github_repo_id"], run_id=run_id
                    )
            for name in (f"runs:{service['github_repo_id']}",):
                conn.execute("INSERT INTO sync_cursors (name, cursor) VALUES (%s,%s) ON CONFLICT (name) DO UPDATE"
                             " SET cursor = EXCLUDED.cursor, updated_at = now()", (name, cursor))  # fmt: skip
    with ctx.tx() as conn:
        conn.execute(
            "INSERT INTO sync_cursors (name, cursor) VALUES ('reconciler','ok') ON CONFLICT (name) DO UPDATE SET updated_at = now()"
        )
    return found
