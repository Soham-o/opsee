"""Services, teams, policies and trusted workflow commits: what administrators manage."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Any

from psycopg import errors as pg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from opsee.core import Actor, Context, audit
from opsee.db import Conn, Row, many, maybe, one
from opsee.domain.policy import Facts, Policy, content_hash, evaluate
from opsee.errors import conflict, invalid, not_found

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{1,62}$")]
Name = r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}"
Repository = Annotated[str, StringConstraints(pattern=rf"^{Name}/{Name}$")]
Image = Annotated[str, StringConstraints(pattern=r"^ghcr\.io/[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*$")]
WorkflowPath = Annotated[str, StringConstraints(pattern=rf"^{Name}/{Name}/\.github/workflows/[A-Za-z0-9._-]+\.ya?ml$")]
GitOpsPath = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]+(/[a-z0-9._-]*[a-z0-9])+\.yaml$")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewService(Body):
    slug: Slug
    team: Slug
    github_repo_id: int = Field(gt=0)
    repo_full_name: Repository
    image_repository: Image
    runtime: str = Field(min_length=1, max_length=50)
    release_branch: str = Field("main", pattern=r"^[A-Za-z0-9._/-]{1,100}$")
    trusted_workflow: WorkflowPath
    depends_on: list[Slug] = Field(default_factory=list, max_length=50)


class ServiceChange(Body):
    repo_full_name: Repository | None = None
    runtime: str | None = Field(None, min_length=1, max_length=50)
    is_active: bool | None = None
    depends_on: list[Slug] | None = Field(None, max_length=50)


class Place(Body):
    policy: str = Field(pattern=r"^[a-z][a-z0-9-]{1,62}@[1-9][0-9]*$")
    gitops_path: GitOpsPath
    argocd_app: Slug
    health_url: str = Field(pattern=r"^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?$", max_length=300)
    auto_promote: bool = False


class PolicyDocument(Body):
    document: dict[str, Any]


class Workflow(Body):
    workflow_path: WorkflowPath
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")


SERVICE = """SELECT s.id, s.slug, t.slug AS team, s.github_repo_id, s.repo_full_name, s.image_repository, s.runtime, s.release_branch,
  s.trusted_workflow, s.is_active FROM services s JOIN teams t ON t.id = s.team_id """


def _complete(conn: Conn, row: Row) -> Row:
    places = many(conn, "SELECT e.slug, e.rank, e.is_production, x.gitops_path, x.argocd_app, x.health_url, x.auto_promote,"
                  " p.name || '@' || p.version AS policy, coalesce((p.document->>'demonstration')::boolean, false) AS demonstration"
                  " FROM service_environments x JOIN environments e ON e.id = x.environment_id JOIN policy_versions p ON p.id = x.policy_version_id"
                  " WHERE x.service_id = %s ORDER BY e.rank", row["id"])  # fmt: skip
    needs = many(
        conn,
        "SELECT s.slug FROM service_dependencies d JOIN services s ON s.id = d.depends_on_id WHERE d.service_id = %s ORDER BY 1",
        row["id"],
    )
    return {**row, "environments": places, "depends_on": [n["slug"] for n in needs]}


def services(conn: Conn, allowed: list[Any]) -> list[Row]:
    return [_complete(conn, r) for r in many(conn, SERVICE + "WHERE s.id = ANY(%s) ORDER BY s.slug", allowed)]


def service(conn: Conn, slug: str, allowed: list[Any], lock: bool = False) -> Row:
    row = maybe(conn, SERVICE + "WHERE s.slug = %s AND s.id = ANY(%s)" + (" FOR UPDATE OF s" if lock else ""), slug, allowed)
    if row is None:
        raise not_found()
    return _complete(conn, row)


def _depend(conn: Conn, service_id: Any, slugs: list[str]) -> None:
    found = many(conn, "SELECT id FROM services WHERE slug = ANY(%s) AND id <> %s", slugs, service_id)
    if len(found) != len(set(slugs)):
        raise invalid("validation_failed", "depends_on names an unknown service, or the service itself")
    conn.execute("DELETE FROM service_dependencies WHERE service_id = %s", (service_id,))
    for item in found:
        conn.execute("INSERT INTO service_dependencies VALUES (%s, %s)", (service_id, item["id"]))


def create_service(conn: Conn, new: NewService, actor: Actor) -> Row:
    team = maybe(conn, "SELECT id FROM teams WHERE slug = %s", new.team)
    if team is None:
        raise invalid("validation_failed", "This team does not exist")
    try:
        with conn.transaction():
            row = one(conn, "INSERT INTO services (slug, team_id, github_repo_id, repo_full_name, image_repository, runtime, release_branch, trusted_workflow)"
                      " VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", new.slug, team["id"], new.github_repo_id, new.repo_full_name, new.image_repository,
                      new.runtime, new.release_branch, new.trusted_workflow)  # fmt: skip
    except pg.UniqueViolation as error:
        raise conflict("version_conflict", "This name or repository is registered already") from error
    _depend(conn, row["id"], new.depends_on)
    audit(conn, actor, "service.created", "service", row["id"], row["id"], **new.model_dump())
    return service(conn, new.slug, [row["id"]])


def update_service(conn: Conn, slug: str, change: ServiceChange, actor: Actor) -> Row:
    row = one(conn, "SELECT id FROM services WHERE slug = %s", slug)
    conn.execute("UPDATE services SET repo_full_name = coalesce(%s, repo_full_name), runtime = coalesce(%s, runtime), is_active = coalesce(%s, is_active)"
                 " WHERE id = %s", (change.repo_full_name, change.runtime, change.is_active, row["id"]))  # fmt: skip
    if change.depends_on is not None:
        _depend(conn, row["id"], change.depends_on)
    audit(conn, actor, "service.updated", "service", row["id"], row["id"], **change.model_dump(exclude_none=True))
    return service(conn, slug, [row["id"]])


def set_environment(conn: Conn, slug: str, environment: str, place: Place, actor: Actor) -> Row:
    row = one(conn, "SELECT id FROM services WHERE slug = %s", slug)
    target = maybe(conn, "SELECT id, is_production FROM environments WHERE slug = %s", environment)
    name, version = place.policy.split("@")
    chosen = maybe(conn, "SELECT id FROM policy_versions WHERE name = %s AND version = %s", name, int(version))
    if target is None or chosen is None:
        raise invalid("validation_failed", "The environment or the policy version does not exist")
    if place.auto_promote and target["is_production"]:
        raise invalid("validation_failed", "Production is never deployed automatically")
    try:
        with conn.transaction():
            conn.execute("INSERT INTO service_environments VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (service_id, environment_id) DO UPDATE SET"
                         " policy_version_id = EXCLUDED.policy_version_id, gitops_path = EXCLUDED.gitops_path, argocd_app = EXCLUDED.argocd_app,"
                         " health_url = EXCLUDED.health_url, auto_promote = EXCLUDED.auto_promote", (row["id"], target["id"], chosen["id"],
                         place.gitops_path, place.argocd_app, place.health_url, place.auto_promote))  # fmt: skip
    except pg.UniqueViolation as error:
        raise conflict("version_conflict", "Another service uses this path or application") from error
    audit(conn, actor, "service.environment_set", "service", row["id"], row["id"], environment=environment, **place.model_dump())
    return service(conn, slug, [row["id"]])


# --- Policies ---------------------------------------------------------------------------------


def _parse(document: dict[str, Any]) -> Policy:
    try:
        return Policy.model_validate(document)
    except ValidationError as error:
        detail = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()[:5])
        raise invalid("policy_invalid", "The policy is not valid", detail) from error


def policies(conn: Conn) -> list[Row]:
    return many(conn, "SELECT p.name, p.version, p.content_sha256, p.created_at, u.github_login AS created_by,"
                " coalesce((p.document->>'demonstration')::boolean, false) AS demonstration FROM policy_versions p JOIN users u ON u.id = p.created_by"
                " ORDER BY p.name, p.version DESC")  # fmt: skip


def policy(conn: Conn, name: str, version: int) -> Row:
    row = maybe(
        conn,
        "SELECT name, version, content_sha256, document, created_at FROM policy_versions WHERE name = %s AND version = %s",
        name,
        version,
    )
    if row is None:
        raise not_found()
    return row


def publish_policy(conn: Conn, name: str, document: dict[str, Any], actor: Actor) -> Row:
    if _parse(document).name != name:
        raise invalid("policy_invalid", "The name in the document differs from the address")
    conn.execute("SELECT pg_advisory_xact_lock(727002)")
    try:
        with conn.transaction():
            row = one(conn, "INSERT INTO policy_versions (name, version, content_sha256, document, created_by) SELECT %s, coalesce(max(version), 0) + 1,"
                      " %s, %s, %s FROM policy_versions WHERE name = %s RETURNING id, name, version, content_sha256", name, content_hash(document),
                      Jsonb(document), actor.id, name)  # fmt: skip
    except pg.UniqueViolation as error:
        raise conflict("version_conflict", "This exact policy is published already") from error
    audit(
        conn,
        actor,
        "policy.published",
        "policy",
        row["id"],
        row["id"],
        name=name,
        version=row["version"],
        sha256=row["content_sha256"],
    )
    return row


def simulate(ctx: Context, conn: Conn, release: Row, environment: str, document: dict[str, Any]) -> Row:
    """What would this policy say about this release now? Nothing is stored."""
    from opsee.evidence import latest

    target = maybe(conn, "SELECT slug, is_production FROM environments WHERE slug = %s", environment)
    if target is None:
        raise invalid("validation_failed", "The environment does not exist")
    verdict = evaluate(
        _parse(document), "deploy", Facts(latest(conn, release["artifact_id"]), is_production=target["is_production"]), ctx.now()
    )
    return {"outcome": verdict.outcome, "approvals": verdict.approvals, "rules": verdict.rules, "simulation": True}


# --- Teams and trusted workflows -----------------------------------------------------------------


def teams(conn: Conn) -> list[Row]:
    members = many(conn, "SELECT t.slug, u.github_user_id, u.github_login, u.is_active, array_agg(m.role::text ORDER BY m.role) AS roles FROM teams t"
                   " JOIN team_memberships m ON m.team_id = t.id JOIN users u ON u.id = m.user_id GROUP BY 1,2,3,4 ORDER BY 1,3")  # fmt: skip
    return [{**t, "members": [{k: v for k, v in m.items() if k != "slug"} for m in members if m["slug"] == t["slug"]]}
            for t in many(conn, "SELECT slug, name FROM teams ORDER BY slug")]  # fmt: skip


def set_member(conn: Conn, slug: str, github_id: int, login: str, roles: list[str], active: bool, actor: Actor) -> Row:
    """Creates the team and the person if they are new. Roles are replaced, not added to."""
    team = one(
        conn,
        "INSERT INTO teams (slug, name) VALUES (%s, %s) ON CONFLICT (slug) DO UPDATE SET slug = EXCLUDED.slug RETURNING id",
        slug,
        slug,
    )
    user = one(conn, "INSERT INTO users (github_user_id, github_login) VALUES (%s,%s) ON CONFLICT (github_user_id) DO UPDATE SET is_active = %s,"
               " github_login = EXCLUDED.github_login RETURNING id", github_id, login, active)  # fmt: skip
    if not active:
        conn.execute("UPDATE users SET is_active = false WHERE id = %s", (user["id"],))
        conn.execute("UPDATE user_sessions SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL", (user["id"],))
    conn.execute("DELETE FROM team_memberships WHERE team_id = %s AND user_id = %s", (team["id"], user["id"]))
    for role in sorted(set(roles)):
        conn.execute("INSERT INTO team_memberships VALUES (%s,%s,%s)", (team["id"], user["id"], role))
    audit(conn, actor, "team.member_set", "user", user["id"], user["id"], team=slug, roles=sorted(set(roles)), is_active=active)
    return {"team": slug, "github_user_id": github_id, "github_login": login, "roles": sorted(set(roles)), "is_active": active}


def workflows(conn: Conn) -> list[Row]:
    return many(conn, "SELECT w.workflow_path, w.commit_sha, w.approved_at, u.github_login AS approved_by, w.revoked_at, w.revoke_reason"
                " FROM trusted_workflow_versions w JOIN users u ON u.id = w.approved_by ORDER BY w.approved_at DESC")  # fmt: skip


def trust(conn: Conn, new: Workflow, actor: Actor) -> Row:
    row = maybe(conn, "INSERT INTO trusted_workflow_versions (workflow_path, commit_sha, approved_by) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING"
                " RETURNING workflow_path, commit_sha, approved_at", new.workflow_path, new.commit_sha, actor.id)  # fmt: skip
    if row is None:
        raise conflict("version_conflict", "This commit was approved or revoked before")
    audit(conn, actor, "workflow.trusted", "user", actor.id, actor.id, **new.model_dump())
    return row


def revoke(ctx: Context, conn: Conn, sha: str, reason: str, actor: Actor) -> Row:
    """New evidence from this commit is refused. Releases that already used it are named, so somebody can look at them."""
    rows = many(conn, "UPDATE trusted_workflow_versions SET revoked_at = now(), revoke_reason = %s WHERE commit_sha = %s AND revoked_at IS NULL"
                " RETURNING workflow_path", reason, sha)  # fmt: skip
    if not rows:
        raise not_found()
    affected = many(conn, "SELECT DISTINCT r.id, s.slug AS service, r.number FROM evidence v JOIN releases r ON r.artifact_id = v.artifact_id JOIN services s"
                    " ON s.id = r.service_id WHERE v.kind = 'provenance' AND v.status = 'verified' AND v.summary->>'signer_commit' = %s ORDER BY 2, 3", sha)  # fmt: skip
    audit(conn, actor, "workflow.revoked", "user", actor.id, actor.id, commit_sha=sha, reason=reason, affected=len(affected))
    return {"commit_sha": sha, "revoked": [r["workflow_path"] for r in rows], "affected_releases": affected}


# --- Pipelines, incidents and audit -----------------------------------------------------------------

RUN = """SELECT p.id, s.slug AS service, p.github_run_id, p.run_attempt, p.event, p.head_branch, p.head_sha, p.pull_request, p.status, p.conclusion,
  p.failure_summary, p.started_at, p.completed_at, extract(epoch FROM p.completed_at - p.started_at)::float AS duration_seconds,
  'https://github.com/' || s.repo_full_name || '/actions/runs/' || p.github_run_id AS url FROM pipeline_runs p JOIN services s ON s.id = p.service_id """


def runs(conn: Conn, allowed: list[Any], slug: str | None, limit: int) -> list[Row]:
    return many(conn, RUN + "WHERE p.service_id = ANY(%s) AND (%s::text IS NULL OR s.slug = %s) ORDER BY p.started_at DESC NULLS LAST LIMIT %s",
                allowed, slug, slug, limit)  # fmt: skip


def run(conn: Conn, allowed: list[Any], run_id: Any) -> Row:
    row = maybe(conn, RUN + "WHERE p.service_id = ANY(%s) AND p.id = %s", allowed, run_id)
    if row is None:
        raise not_found()
    jobs = many(
        conn,
        "SELECT name, conclusion, failed_step, started_at, completed_at FROM pipeline_jobs WHERE pipeline_run_id = %s ORDER BY started_at",
        run_id,
    )
    return {**row, "jobs": jobs}


def recovery_decisions(conn: Conn, incident_id: Any) -> list[Row]:
    return many(conn, "SELECT x.decision, x.reason, x.target_deployment_id, x.decided_at, u.github_login AS decided_by FROM recovery_decisions x"
                " JOIN users u ON u.id = x.decided_by WHERE x.incident_id = %s ORDER BY x.decided_at", incident_id)  # fmt: skip


def audit_events(
    conn: Conn, allowed: list[Any] | None, filters: dict[str, Any], since: dt.datetime | None, before: int | None, limit: int
) -> Row:
    """Administrators see everything. Others see what belongs to releases and incidents of their services."""
    rows = many(conn, "SELECT a.* FROM audit_events a WHERE (%(all)s OR a.correlation_id IN (SELECT correlation_id FROM releases WHERE service_id = ANY(%(s)s))"
                " OR (a.entity_type = 'incident' AND a.entity_id IN (SELECT id FROM incidents WHERE service_id = ANY(%(s)s))))"
                " AND (%(entity_type)s::text IS NULL OR a.entity_type = %(entity_type)s) AND (%(entity_id)s::uuid IS NULL OR a.entity_id = %(entity_id)s)"
                " AND (%(actor_id)s::text IS NULL OR a.actor_id = %(actor_id)s) AND (%(action)s::text IS NULL OR a.action = %(action)s)"
                " AND (%(since)s::timestamptz IS NULL OR a.occurred_at >= %(since)s) AND (%(before)s::bigint IS NULL OR a.seq < %(before)s)"
                " ORDER BY a.seq DESC LIMIT %(limit)s", named={**filters, "all": allowed is None, "s": allowed or [], "since": since, "before": before,
                                                              "limit": limit})  # fmt: skip
    return {"items": rows, "next_before": rows[-1]["seq"] if len(rows) == limit else None}
