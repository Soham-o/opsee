"""The HTTP API. Every route states who may call it in `x-access`; a test compares that with the specification."""

import contextlib
import datetime as dt
import hashlib
import hmac
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, FastAPI, Header, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from psycopg.types.json import Jsonb
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from opsee import access, deploy, evidence, incidents, intake, registry, telemetry, views
from opsee.access import Caller
from opsee.core import Context, audit, lock_deployment, lock_release, move_release
from opsee.db import Conn, Row, is_current, many, maybe, one
from opsee.domain.states import ACTIVE_DEPLOYMENT, CANCELLABLE_DEPLOYMENT
from opsee.errors import Problem, TemporaryFailure, conflict, invalid, not_found
from opsee.worker import record_receipt

log = logging.getLogger("opsee.api")
MAX_BODY = 1024 * 1024
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self';"
    " font-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=2000)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{1,62}$")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WithReason(Body):
    reason: Reason


class Promote(Body):
    environment: Slug


class Rollback(WithReason):
    target_deployment_id: uuid.UUID | None = None


class Decision(WithReason):
    decision: Literal["approve", "reject"]
    digest: str
    policy_evaluation_id: uuid.UUID


class Recovery(WithReason):
    decision: Literal["fix_forward", "older_safe_version", "hold"]
    target_deployment_id: uuid.UUID | None = None


class Resolve(Body):
    resolution: Reason


class Simulate(Body):
    release_id: uuid.UUID
    environment: Slug
    document: dict[str, Any]


class Members(Body):
    roles: list[Literal["viewer", "developer", "release_manager", "security_approver"]] = Field(max_length=4)
    github_login: str = Field(max_length=100)
    is_active: bool = True


class TokenRequest(Body):
    name: Slug
    scopes: list[Literal["releases:read", "approvals:read", "incidents:read", "notifications:receipt"]] = Field(
        min_length=1, max_length=4
    )
    days: int = Field(ge=1, le=365)


class Receipt(Body):
    status: Literal["sent", "failed"]
    channel: str = Field(max_length=100)
    detail: str = Field("", max_length=500)


class Guard:
    """Limits the body, adds the security headers, a correlation ID and the response time. Plain ASGI."""

    def __init__(self, app: ASGIApp, secure: bool) -> None:
        self._app = app
        self._headers = [(k.lower().encode(), v.encode()) for k, v in HEADERS.items()]
        if secure:
            self._headers.append((b"strict-transport-security", b"max-age=31536000"))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        size, status, start, identifier = 0, 500, time.perf_counter(), str(uuid.uuid4())
        started = False

        async def limited() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BODY:
                raise Problem(413, "body_too_large", "The request is larger than 1 MB")
            return message

        async def finish(message: Message) -> None:
            nonlocal status, started
            if message["type"] == "http.response.start":
                started, status = True, message["status"]
                own = {k for k, _ in message["headers"]}
                message["headers"] = [
                    *message["headers"],
                    *(h for h in self._headers if h[0] not in own),
                    (b"x-correlation-id", identifier.encode()),
                ]
                if scope["path"].startswith("/api/") and b"cache-control" not in own:
                    message["headers"].append((b"cache-control", b"no-store"))
            await send(message)

        scope.setdefault("state", {})["correlation"] = identifier
        with telemetry.follow(f"{scope['method']} request", identifier):
            try:
                await self._app(scope, limited, finish)
            except Problem as found:  # only from `limited`, while the framework was reading the body
                if started:
                    raise
                await answer(found, identifier)(scope, receive, finish)
            finally:
                route = getattr(scope.get("route"), "path", "other")
                telemetry.HTTP_SECONDS.labels(scope["method"], route, str(status)).observe(time.perf_counter() - start)


def answer(found: Problem, correlation: str) -> JSONResponse:
    content = {"type": f"https://opsee.dev/problems/{found.code.replace('_', '-')}", "title": found.title, "status": found.status, "code": found.code,
               "detail": found.detail, "correlation_id": correlation}  # fmt: skip
    headers = {"Retry-After": str(found.retry_after)} if found.retry_after else None
    return JSONResponse(content, found.status, headers, "application/problem+json")


class Api:
    """The routes and the few helpers they share."""

    def __init__(self, ctx: Context, sign_in: access.GitHubSignIn) -> None:
        self.ctx, self.sign_in = ctx, sign_in
        self.changes = access.RateLimit(ctx.settings.changes_per_minute)
        self.logins = access.RateLimit(ctx.settings.logins_per_minute)

    def caller(self, request: Request) -> Caller:
        with self.ctx.tx() as conn:
            found = access.identify(self.ctx, conn, request)
        if request.method not in ("GET", "HEAD"):
            self.changes.check(found.id)
            self.changes.record(found.id)
        return found

    def scoped(self, request: Request, scope: str | None) -> Caller:
        """For reading: any signed-in user, or a token with this scope."""
        found = self.caller(request)
        if found.kind == "token" and scope not in found.scopes:
            raise access.refuse(
                self.ctx,
                found,
                "user_session_required" if scope is None else "role_required",
                "This token may not do that",
                request,
            )
        return found

    def user(self, request: Request) -> Caller:
        found = self.caller(request)
        if found.kind != "user":
            raise access.refuse(self.ctx, found, "user_session_required", "Only a signed-in person can do this", request)
        return found

    def admin(self, request: Request) -> Caller:
        found = self.user(request)
        if not found.is_admin:
            raise access.refuse(self.ctx, found, "role_required", "This needs a platform administrator", request)
        return found

    def need(self, conn: Conn, caller: Caller, service_id: Any, request: Request, *roles: str) -> None:
        access.require_visible(conn, caller, service_id)
        if not access.roles(conn, caller, service_id) & set(roles):
            raise access.refuse(self.ctx, caller, "role_required", f"This needs the team role {' or '.join(roles)}", request)

    def once(self, request: Request, caller: Caller, body: BaseModel | None, status: int, work: Callable[[Conn], Any]) -> Response:
        """Run a change exactly once per `Idempotency-Key`. Its effect and the stored answer share a transaction."""
        key = request.headers.get("idempotency-key", "")
        if not 8 <= len(key) <= 200:
            raise Problem(400, "idempotency_key_missing", "Send an Idempotency-Key header with 8 to 200 characters")
        content = f"{request.method} {request.url.path} {body.model_dump_json() if body else ''}"
        digest, principal = hashlib.sha256(content.encode()).hexdigest(), f"{caller.kind}:{caller.id}"
        with self.ctx.tx() as conn:
            # A second request with the same key waits here until the first one has finished.
            new = maybe(conn, "INSERT INTO idempotency_keys (principal, key, request_sha256) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING key",
                        principal, key, digest)  # fmt: skip
            if new is None:
                old = one(conn, "SELECT * FROM idempotency_keys WHERE principal = %s AND key = %s", principal, key)
                if old["request_sha256"] != digest:
                    raise invalid("idempotency_key_reused", "This Idempotency-Key was used for another request")
                return JSONResponse(old["response_body"], old["response_status"], {"Idempotency-Replayed": "true"})
            result = jsonable_encoder(work(conn))
            conn.execute("UPDATE idempotency_keys SET response_status = %s, response_body = %s WHERE principal = %s AND key = %s",
                         (status, Jsonb(result), principal, key))  # fmt: skip
        return JSONResponse(result, status)


def tagged(row: Any) -> str:
    return '"' + hashlib.sha256(json.dumps(jsonable_encoder(row), sort_keys=True).encode()).hexdigest()[:32] + '"'


def with_tag(row: Any, status: int = 200) -> Response:
    return JSONResponse(jsonable_encoder(row), status, {"ETag": tagged(row)})


def check_tag(row: Any, if_match: str | None) -> None:
    if if_match is None:
        raise Problem(428, "if_match_missing", "Send the ETag of the version you are changing in If-Match")
    if not hmac.compare_digest(if_match, tagged(row)):
        raise conflict("version_conflict", "Somebody else changed this in the meantime", "Load it again and repeat your change.")


def access_rule(rule: str, idempotent: bool = False) -> dict[str, Any]:
    return {"openapi_extra": {"x-access": rule, "x-idempotent": idempotent}}


Query = Annotated[str | None, Field(max_length=200)]


def routes(api: Api) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    ctx = api.ctx

    def reader(scope: str | None) -> Callable[[Request], Caller]:
        def check(request: Request) -> Caller:
            return api.scoped(request, scope)

        return check

    Releases = Annotated[Caller, Depends(reader("releases:read"))]
    Approvals = Annotated[Caller, Depends(reader("approvals:read"))]
    Incidents = Annotated[Caller, Depends(reader("incidents:read"))]
    Viewer = Annotated[Caller, Depends(reader(None))]
    User = Annotated[Caller, Depends(api.user)]
    Admin = Annotated[Caller, Depends(api.admin)]

    # --- Releases ---

    @router.get("/releases", **access_rule("viewer, `releases:read`"))
    def list_releases(
        caller: Releases,
        service: Query = None,
        status: Query = None,
        environment: Query = None,
        limit: int = 50,
        cursor: Query = None,
    ) -> Any:
        with ctx.tx() as conn:
            where, values = ["r.service_id = ANY(%s)"], list[Any]([access.visible(conn, caller)])
            for column, value in (("s.slug", service), ("r.status::text", status)):
                if value:
                    where, values = [*where, f"{column} = %s"], [*values, value]
            if environment:
                where.append(
                    "EXISTS (SELECT 1 FROM deployments d WHERE d.release_id = r.id AND d.environment_id = environment_id(%s) AND d.status = 'succeeded')"
                )
                values.append(environment)
            return views.page(conn, views.RELEASE, where, values, "r.created_at,r.id", limit, cursor)

    def load(conn: Conn, caller: Caller, release_id: uuid.UUID) -> Row:
        row = views.release(conn, release_id)
        access.require_visible(conn, caller, row["service_id"])
        return row

    @router.get("/releases/{release_id}", **access_rule("viewer, `releases:read`"))
    def get_release(release_id: uuid.UUID, caller: Releases) -> Any:
        with ctx.tx() as conn:
            row = load(conn, caller, release_id)
            detail = {**views.release_detail(conn, row), "my_roles": sorted(access.roles(conn, caller, row["service_id"]))}
            return with_tag(detail)

    @router.get("/releases/{release_id}/timeline", **access_rule("viewer"))
    def get_timeline(release_id: uuid.UUID, caller: Viewer) -> Any:
        with ctx.tx() as conn:
            return {"items": views.timeline(conn, load(conn, caller, release_id))}

    @router.get("/releases/{release_id}/export", **access_rule("viewer"))
    def get_export(release_id: uuid.UUID, caller: Viewer) -> Response:
        with ctx.tx() as conn:
            row = load(conn, caller, release_id)
            name = f"{row['service']}-release-{row['number']}.json"
            return JSONResponse(
                jsonable_encoder(views.export(conn, row)), headers={"Content-Disposition": f'attachment; filename="{name}"'}
            )

    @router.post("/releases/{release_id}/evidence/refresh", **access_rule("developer", True))
    def refresh(release_id: uuid.UUID, request: Request, caller: User) -> Response:
        def work(conn: Conn) -> Any:
            api.need(conn, caller, load(conn, caller, release_id)["service_id"], request, "developer", "release_manager")
            evidence.refresh(ctx, conn, lock_release(conn, release_id), caller.actor)
            return views.public(views.release(conn, release_id))

        return api.once(request, caller, None, 202, work)

    @router.post("/releases/{release_id}/resume", **access_rule("release_manager", True))
    def resume(release_id: uuid.UUID, body: WithReason, request: Request, caller: User) -> Response:
        def work(conn: Conn) -> Any:
            api.need(conn, caller, load(conn, caller, release_id)["service_id"], request, "release_manager")
            release = lock_release(conn, release_id)
            if release["status"] != "halted":
                raise conflict("illegal_transition", "Only a halted release can be resumed")
            move_release(conn, release, "promoting", caller.actor, body.reason)
            return views.public(views.release(conn, release_id))

        return api.once(request, caller, body, 200, work)

    @router.post("/releases/{release_id}/cancel", **access_rule("release_manager", True))
    def cancel_release(release_id: uuid.UUID, body: WithReason, request: Request, caller: User) -> Response:
        def work(conn: Conn) -> Any:
            api.need(conn, caller, load(conn, caller, release_id)["service_id"], request, "release_manager")
            release = lock_release(conn, release_id)
            for found in many(conn, "SELECT id FROM deployments WHERE release_id = %s AND status = ANY(%s::deployment_status[])", release_id,
                              list(ACTIVE_DEPLOYMENT)):  # fmt: skip
                deploy.cancel(
                    conn, lock_deployment(conn, found["id"]), caller.actor, body.reason
                )  # refuses once a commit has started
            move_release(conn, release, "cancelled", caller.actor, body.reason)
            return views.public(views.release(conn, release_id))

        return api.once(request, caller, body, 200, work)

    # --- Deployments ---

    @router.post(
        "/releases/{release_id}/deployments", **access_rule("developer (`dev`, `staging`), release_manager (`prod-sim`)", True)
    )
    def promote(release_id: uuid.UUID, body: Promote, request: Request, caller: User) -> Response:
        def work(conn: Conn) -> Any:
            row = load(conn, caller, release_id)
            production = maybe(conn, "SELECT is_production FROM environments WHERE slug = %s", body.environment)
            wanted = ("release_manager",) if production and production["is_production"] else ("developer", "release_manager")
            api.need(conn, caller, row["service_id"], request, *wanted)
            made = deploy.request(ctx, conn, release_id, body.environment, caller.actor, caller.id)
            return views.public(views.deployment(conn, made["id"]))

        return api.once(request, caller, body, 202, work)

    def load_deployment(conn: Conn, caller: Caller, deployment_id: uuid.UUID) -> Row:
        row = views.deployment(conn, deployment_id)
        access.require_visible(conn, caller, row["service_id"])
        return row

    @router.get("/deployments/{deployment_id}", **access_rule("viewer, `releases:read`"))
    def get_deployment(deployment_id: uuid.UUID, caller: Releases) -> Any:
        with ctx.tx() as conn:
            load_deployment(conn, caller, deployment_id)
            return with_tag(views.public(views.deployment_detail(conn, deployment_id)))

    @router.post("/deployments/{deployment_id}/cancel", **access_rule("release_manager", True))
    def cancel_deployment(deployment_id: uuid.UUID, body: WithReason, request: Request, caller: User) -> Response:
        def work(conn: Conn) -> Any:
            api.need(conn, caller, load_deployment(conn, caller, deployment_id)["service_id"], request, "release_manager")
            dep = lock_deployment(conn, deployment_id)
            if dep["status"] not in CANCELLABLE_DEPLOYMENT:
                raise conflict("illegal_transition", f"A deployment that is {dep['status']} cannot be cancelled")
            deploy.cancel(conn, dep, caller.actor, body.reason)
            return views.public(views.deployment(conn, deployment_id))

        return api.once(request, caller, body, 200, work)

    @router.post("/deployments/{deployment_id}/rollback", **access_rule("release_manager", True))
    def rollback(deployment_id: uuid.UUID, body: Rollback, request: Request, caller: User) -> Response:
        def work(conn: Conn) -> Any:
            api.need(conn, caller, load_deployment(conn, caller, deployment_id)["service_id"], request, "release_manager")
            made = deploy.request_rollback(
                ctx, conn, lock_deployment(conn, deployment_id), body.target_deployment_id, {"id": caller.id}, body.reason
            )
            return views.public(views.deployment(conn, made))

        return api.once(request, caller, body, 202, work)

    @router.get("/deployments/{deployment_id}/rollback-candidates", **access_rule("viewer"))
    def candidates(deployment_id: uuid.UUID, caller: Viewer) -> Any:
        with ctx.tx() as conn:
            load_deployment(conn, caller, deployment_id)
            return {"items": views.rollback_candidates(ctx, conn, deployment_id)}

    # --- Approvals ---

    @router.get("/approvals", **access_rule("viewer, `approvals:read`"))
    def list_approvals(caller: Approvals, status: Query = None, limit: int = 50, cursor: Query = None) -> Any:
        with ctx.tx() as conn:
            where, values = ["d.service_id = ANY(%s)"], list[Any]([access.visible(conn, caller)])
            if status:
                where, values = [*where, "q.status::text = %s"], [*values, status]
            return views.page(conn, views.APPROVAL, where, values, "q.requested_at,q.id", limit, cursor)

    @router.get("/approvals/{approval_id}", **access_rule("viewer, `approvals:read`"))
    def get_approval(approval_id: uuid.UUID, caller: Approvals) -> Any:
        with ctx.tx() as conn:
            row = views.approval_detail(ctx, conn, approval_id)
            access.require_visible(conn, caller, row["service_id"])
            mine = access.roles(conn, caller, row["service_id"])
            return {**views.public(row), "can_decide": row["required_role"] in mine}

    @router.post("/approvals/{approval_id}/decision", **access_rule("**User** with the required role", True))
    def decide(approval_id: uuid.UUID, body: Decision, request: Request, caller: User) -> Response:
        def work(conn: Conn) -> Any:
            row = maybe(conn, "SELECT d.service_id, q.required_role::text, e.is_production FROM approval_requests q JOIN deployments d ON d.id = q.deployment_id"
                        " JOIN environments e ON e.id = d.environment_id WHERE q.id = %s", approval_id)  # fmt: skip
            if row is None:
                raise not_found()
            api.need(conn, caller, row["service_id"], request, row["required_role"])
            if row["is_production"] and not caller.recent:
                raise Problem(403, "recent_sign_in_required", "Sign in again before you decide about production")
            try:
                deploy.decide(
                    ctx, conn, approval_id, caller.row, body.decision, body.reason, body.digest, body.policy_evaluation_id
                )
            except Problem as found:
                if found.code == "self_approval_not_allowed":
                    raise access.refuse(ctx, caller, found.code, found.title, request) from found
                raise
            return views.public(views.approval_detail(ctx, conn, approval_id))

        return api.once(request, caller, body, 200, work)

    # --- Registry, policy and administration ---

    @router.get("/services", **access_rule("viewer"))
    def list_services(caller: Viewer) -> Any:
        with ctx.tx() as conn:
            return {"items": registry.services(conn, access.visible(conn, caller))}

    @router.get("/services/{slug}", **access_rule("viewer"))
    def get_service(slug: str, caller: Viewer) -> Any:
        with ctx.tx() as conn:
            return with_tag(registry.service(conn, slug, access.visible(conn, caller)))

    @router.post("/services", **access_rule("administrator", True))
    def add_service(body: registry.NewService, request: Request, caller: Admin) -> Response:
        return api.once(request, caller, body, 201, lambda conn: registry.create_service(conn, body, caller.actor))

    @router.patch("/services/{slug}", **access_rule("administrator"))
    def change_service(
        slug: str, body: registry.ServiceChange, caller: Admin, if_match: Annotated[str | None, Header()] = None
    ) -> Any:
        with ctx.tx() as conn:
            check_tag(registry.service(conn, slug, access.visible(conn, caller), lock=True), if_match)
            return with_tag(registry.update_service(conn, slug, body, caller.actor))

    @router.put("/services/{slug}/environments/{environment}", **access_rule("administrator"))
    def set_environment(
        slug: str, environment: str, body: registry.Place, caller: Admin, if_match: Annotated[str | None, Header()] = None
    ) -> Any:
        with ctx.tx() as conn:
            check_tag(registry.service(conn, slug, access.visible(conn, caller), lock=True), if_match)
            return with_tag(registry.set_environment(conn, slug, environment, body, caller.actor))

    @router.get("/policies", **access_rule("viewer"))
    def list_policies(caller: Viewer) -> Any:
        with ctx.tx() as conn:
            return {"items": registry.policies(conn)}

    @router.get("/policies/{name}/versions/{version}", **access_rule("viewer"))
    def get_policy(name: str, version: int, caller: Viewer) -> Any:
        with ctx.tx() as conn:
            return registry.policy(conn, name, version)

    @router.post("/policies/{name}/versions", **access_rule("administrator", True))
    def publish_policy(name: Slug, body: registry.PolicyDocument, request: Request, caller: Admin) -> Response:
        return api.once(request, caller, body, 201, lambda conn: registry.publish_policy(conn, name, body.document, caller.actor))

    @router.post("/policies/simulate", **access_rule("developer"))
    def simulate(body: Simulate, request: Request, caller: User) -> Any:
        with ctx.tx() as conn:
            row = load(conn, caller, body.release_id)
            api.need(conn, caller, row["service_id"], request, "developer", "release_manager")
            return registry.simulate(ctx, conn, row, body.environment, body.document)

    @router.get("/teams", **access_rule("administrator"))
    def list_teams(caller: Admin) -> Any:
        with ctx.tx() as conn:
            return {"items": registry.teams(conn)}

    @router.put("/teams/{slug}/members/{github_id}", **access_rule("administrator"))
    def set_member(slug: Slug, github_id: int, body: Members, caller: Admin) -> Any:
        with ctx.tx() as conn:
            return registry.set_member(conn, slug, github_id, body.github_login, list(body.roles), body.is_active, caller.actor)

    @router.get("/trusted-workflows", **access_rule("administrator"))
    def list_workflows(caller: Admin) -> Any:
        with ctx.tx() as conn:
            return {"items": registry.workflows(conn)}

    @router.post("/trusted-workflows", **access_rule("administrator"))
    def trust_workflow(body: registry.Workflow, caller: Admin) -> Response:
        with ctx.tx() as conn:
            return JSONResponse(jsonable_encoder(registry.trust(conn, body, caller.actor)), 201)

    @router.post("/trusted-workflows/{sha}/revoke", **access_rule("administrator"))
    def revoke_workflow(sha: str, body: WithReason, caller: Admin) -> Any:
        with ctx.tx() as conn:
            return registry.revoke(ctx, conn, sha, body.reason, caller.actor)

    @router.post("/tokens", **access_rule("administrator"))
    def add_token(body: TokenRequest, caller: Admin) -> Response:
        with ctx.tx() as conn:
            row, value = access.issue_token(conn, body.name, list(body.scopes), body.days, caller.actor)
        return JSONResponse(jsonable_encoder({**row, "token": value}), 201)

    @router.delete("/tokens/{token_id}", status_code=204, **access_rule("administrator"))
    def revoke_token(token_id: uuid.UUID, caller: Admin) -> None:
        with ctx.tx() as conn:
            if (
                maybe(conn, "UPDATE api_tokens SET revoked_at = coalesce(revoked_at, now()) WHERE id = %s RETURNING id", token_id)
                is None
            ):
                raise not_found()
            audit(conn, caller.actor, "token.revoked", "token", token_id, token_id)

    # --- Pipelines, incidents, audit and reports ---

    @router.get("/pipeline-runs", **access_rule("viewer"))
    def list_runs(caller: Viewer, service: Query = None, limit: int = 50) -> Any:
        with ctx.tx() as conn:
            return {"items": registry.runs(conn, access.visible(conn, caller), service, max(1, min(limit, 200)))}

    @router.get("/pipeline-runs/{run_id}", **access_rule("viewer"))
    def get_run(run_id: uuid.UUID, caller: Viewer) -> Any:
        with ctx.tx() as conn:
            return registry.run(conn, access.visible(conn, caller), run_id)

    @router.get("/incidents", **access_rule("viewer, `incidents:read`"))
    def list_incidents(
        caller: Incidents, state: Literal["open", "closed"] | None = None, limit: int = 50, cursor: Query = None
    ) -> Any:
        with ctx.tx() as conn:
            where, values = ["i.service_id = ANY(%s)"], [access.visible(conn, caller)]
            if state:
                where.append("i.resolved_at IS NULL" if state == "open" else "i.resolved_at IS NOT NULL")
            found = views.page(conn, views.INCIDENT, where, values, "i.opened_at,i.id", limit, cursor)
            for item in found["items"]:
                item["recovery_decisions"] = registry.recovery_decisions(conn, item["id"])
            return found

    def incident_change(wanted: tuple[str, ...], request: Request, caller: Caller, incident_id: uuid.UUID, body: BaseModel | None,
                        status: int, work: Callable[[Conn, Row], Any]) -> Response:  # fmt: skip
        def inner(conn: Conn) -> Any:
            found = incidents.lock(conn, incident_id)
            api.need(conn, caller, found["service_id"], request, *wanted)
            result = work(conn, found)
            return result if result is not None else views.public(one(conn, views.INCIDENT + "WHERE i.id = %s", incident_id))

        return api.once(request, caller, body, status, inner)

    @router.post("/incidents/{incident_id}/acknowledge", **access_rule("developer", True))
    def acknowledge(incident_id: uuid.UUID, request: Request, caller: User) -> Response:
        return incident_change(("developer", "release_manager"), request, caller, incident_id, None, 200,
                               lambda conn, i: incidents.acknowledge(conn, i, caller.actor))  # fmt: skip

    @router.post("/incidents/{incident_id}/recovery-decisions", **access_rule("**User** with release_manager", True))
    def recover(incident_id: uuid.UUID, body: Recovery, request: Request, caller: User) -> Response:
        return incident_change(("release_manager",), request, caller, incident_id, body, 201,
                               lambda conn, i: incidents.decide_recovery(ctx, conn, i, caller.row, body.decision, body.reason, body.target_deployment_id))  # fmt: skip

    @router.post("/incidents/{incident_id}/resolve", **access_rule("release_manager", True))
    def resolve(incident_id: uuid.UUID, body: Resolve, request: Request, caller: User) -> Response:
        return incident_change(("release_manager",), request, caller, incident_id, body, 200,
                               lambda conn, i: incidents.resolve(ctx, conn, i, caller.actor, body.resolution))  # fmt: skip

    @router.get("/audit-events", **access_rule("viewer"))
    def audit_events(caller: Viewer, entity_type: Query = None, entity_id: uuid.UUID | None = None, actor: Query = None, action: Query = None,
                     since: dt.datetime | None = None, before: int | None = None, limit: int = 100) -> Any:  # fmt: skip
        with ctx.tx() as conn:
            filters = {"entity_type": entity_type, "entity_id": entity_id, "actor_id": actor, "action": action}
            return registry.audit_events(
                conn, None if caller.is_admin else access.visible(conn, caller), filters, since, before, max(1, min(limit, 200))
            )

    @router.get("/audit-events/verify", **access_rule("viewer"))
    def verify_audit(caller: Viewer) -> Any:
        with ctx.tx() as conn:
            broken = maybe(conn, "SELECT broken_seq FROM audit_verify()")
            head = maybe(conn, "SELECT seq, hash FROM audit_events ORDER BY seq DESC LIMIT 1")
            return {"intact": broken is None, "broken_seq": broken["broken_seq"] if broken else None, "head": head}

    @router.get("/reports/delivery", **access_rule("viewer"))
    def delivery(caller: Viewer, days: Annotated[int, Field(ge=1, le=366)] = 30) -> Any:
        with ctx.tx() as conn:
            return views.delivery(conn, access.visible(conn, caller), days)

    # --- Integration and sign-in ---

    @router.post("/webhooks/github", status_code=202, **access_rule("Signature"))
    async def webhook(request: Request) -> Any:
        body = await request.body()
        return await run_in_threadpool(_webhook, ctx, request.headers, body)

    @router.post("/notifications/{notification_id}/receipt", status_code=204, **access_rule("`notifications:receipt`"))
    def receipt(
        notification_id: uuid.UUID, body: Receipt, request: Request, caller: Annotated[Caller, Depends(api.caller)]
    ) -> None:
        if "notifications:receipt" not in caller.scopes:
            raise access.refuse(ctx, caller, "role_required", "This needs a token for receipts", request)
        with ctx.tx() as conn:
            if not record_receipt(conn, notification_id, body.model_dump()):
                raise not_found()

    @router.get("/auth/login", **access_rule("Public or session"))
    def login(request: Request, return_to: Query = "/") -> Response:
        api.logins.check(address(request))
        target, state = access.start_sign_in(ctx, api.sign_in, return_to or "/")
        response = RedirectResponse(target, 302)
        response.set_cookie(
            "opsee_state",
            state,
            max_age=600,
            httponly=True,
            secure=ctx.settings.secure_cookies,
            samesite="lax",
            path="/api/v1/auth",
        )
        return response

    @router.get("/auth/callback", **access_rule("Public or session"))
    def callback(request: Request, code: Query = "", state: Query = "") -> Response:
        api.logins.check(address(request))
        try:
            value, target = access.finish_sign_in(ctx, api.sign_in, code or "", state or "", request.cookies.get("opsee_state", ""))
        except Problem:
            api.logins.record(address(request))
            raise
        response = RedirectResponse(target, 302)
        response.delete_cookie("opsee_state", path="/api/v1/auth")
        response.set_cookie(access.cookie_name(ctx), value, max_age=access.SESSION_HOURS * 3600, httponly=True, secure=ctx.settings.secure_cookies,
                            samesite="lax", path="/")  # fmt: skip
        return response

    @router.post("/auth/logout", status_code=204, **access_rule("Public or session"))
    def logout(request: Request, response: Response, caller: User) -> None:
        with ctx.tx() as conn:
            conn.execute(
                "UPDATE user_sessions SET revoked_at = now() WHERE id_sha256 = %s",
                (access.digest(request.cookies[access.cookie_name(ctx)]),),
            )
        response.delete_cookie(access.cookie_name(ctx), path="/", secure=ctx.settings.secure_cookies, httponly=True, samesite="lax")

    @router.get("/auth/me", **access_rule("Public or session"))
    def me(caller: User) -> Any:
        with ctx.tx() as conn:
            teams = many(conn, "SELECT t.slug AS team, array_agg(m.role::text ORDER BY m.role) AS roles FROM team_memberships m JOIN teams t"
                         " ON t.id = m.team_id WHERE m.user_id = %s GROUP BY t.slug ORDER BY 1", caller.id)  # fmt: skip
        return {"github_login": caller.row["github_login"], "is_platform_admin": caller.is_admin, "teams": teams, "csrf_token": caller.row["csrf_token"],
                "demo_mode": ctx.settings.demo_mode, "recent_sign_in": caller.recent}  # fmt: skip

    return router


def address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _webhook(ctx: Context, headers: Any, body: bytes) -> dict[str, str]:
    """The signature decides which App sent it. Nothing is stored before it has been checked."""
    given = headers.get("x-hub-signature-256", "")
    app = None
    for name, secret in (("reader", ctx.settings.reader_webhook_secret), ("deployer", ctx.settings.deployer_webhook_secret)):
        key = secret.get_secret_value().encode()
        wanted = "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
        if key and hmac.compare_digest(given.encode(), wanted.encode()):
            app = name
    if app is None:
        telemetry.WEBHOOKS.labels("invalid_signature").inc()
        raise Problem(401, "invalid_signature", "The signature is missing or wrong")
    try:
        delivery = str(uuid.UUID(headers.get("x-github-delivery", "")))
        outcome = intake.accept_webhook(ctx, app, delivery, headers.get("x-github-event", "")[:50], body)
    except (ValueError, AttributeError, TypeError) as error:
        raise invalid("validation_failed", "This is not a GitHub delivery") from error
    telemetry.WEBHOOKS.labels(outcome).inc()
    return {"status": outcome}


def create_app(ctx: Context, sign_in: access.GitHubSignIn) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        ctx.pool.close()

    app = FastAPI(title="OP.see", version="1", openapi_url="/api/v1/openapi.json", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.include_router(routes(Api(ctx, sign_in)))

    def correlation(request: Request) -> str:
        return str(request.scope.get("state", {}).get("correlation", ""))

    @app.exception_handler(Problem)
    async def on_problem(request: Request, found: Problem) -> Response:
        return answer(found, correlation(request))

    @app.exception_handler(RequestValidationError)
    async def on_invalid(request: Request, found: RequestValidationError) -> Response:
        detail = "; ".join(f"{'.'.join(str(p) for p in e['loc'][1:])}: {e['msg']}" for e in found.errors()[:5])
        return answer(invalid("validation_failed", "The request is not valid", detail), correlation(request))

    @app.exception_handler(HTTPException)
    async def on_http(request: Request, found: HTTPException) -> Response:
        code = {404: "not_found", 405: "method_not_allowed"}.get(found.status_code, "request_failed")
        return answer(Problem(found.status_code, code, str(found.detail)), correlation(request))

    async def on_outage(request: Request, found: Exception) -> Response:
        log.error("dependency unavailable: %s", type(found).__name__)
        return answer(
            Problem(503, "dependency_unavailable", "A part of OP.see is not reachable", retry_after=10), correlation(request)
        )

    for kind in (PoolTimeout, psycopg.OperationalError, TemporaryFailure):
        app.add_exception_handler(kind, on_outage)

    @app.exception_handler(Exception)
    async def on_error(request: Request, found: Exception) -> Response:
        return answer(Problem(500, "internal_error", "Something went wrong"), correlation(request))

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    def readyz() -> dict[str, str]:
        with ctx.tx() as conn:
            if not is_current(conn):
                raise Problem(503, "dependency_unavailable", "The database needs a migration", retry_after=10)
        return {"status": "ready"}

    if ctx.settings.static_dir:
        app.mount("/", Dashboard(directory=ctx.settings.static_dir, html=True))
    app.add_middleware(Guard, secure=ctx.settings.secure_cookies)
    return app


class Dashboard(StaticFiles):
    """Serves the built dashboard. Unknown paths outside the API are pages of the dashboard itself."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404 or path.startswith(("api", "assets")):
                raise
            return await super().get_response("index.html", scope)
