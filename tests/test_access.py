"""Every endpoint against every kind of caller, and the sign-in itself."""

from __future__ import annotations

import base64
import hashlib
import pathlib
import re
import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import STANDARD, Rig
from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).parents[1]
CALLERS = ("nobody", "stranger", "viewer", "developer", "release_manager", "security_approver", "administrator", "releases:read", "approvals:read",
           "incidents:read", "notifications:receipt")  # fmt: skip


def specified() -> dict[tuple[str, str], tuple[str, bool]]:
    """The endpoint tables of docs/API_SPECIFICATION.md."""
    found = {}
    for line in (ROOT / "docs/API_SPECIFICATION.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if line.startswith("| `") and len(cells) == 4:
            for method, path in re.findall(r"`(GET|POST|PUT|PATCH|DELETE) (/[^`]*)`", cells[0]):
                found[method, re.sub(r"\{[^}]+\}", "{}", path)] = (cells[2], cells[3] == "✓")
    return found


def built(rig: Rig) -> dict[tuple[str, str], tuple[str, bool]]:
    found = {}
    for path, methods in rig.app.openapi()["paths"].items():
        for method, item in methods.items():
            found[method.upper(), re.sub(r"\{[^}]+\}", "{}", path.removeprefix("/api/v1"))] = (
                item["x-access"],
                item["x-idempotent"],
            )
    return found


def test_the_api_is_what_the_specification_says(rig: Rig) -> None:
    wanted = {k: v for k, v in specified().items() if k[1] not in ("/healthz", "/readyz", "/metrics")}
    assert len(wanted) > 40
    assert built(rig) == wanted


def may(rule: str, caller: str) -> bool:
    if rule.startswith("viewer"):
        return caller not in ("nobody",) and ("`" + caller + "`" in rule if ":" in caller else True)
    if rule == "administrator":
        return caller == "administrator"
    if rule == "developer":
        return caller in ("developer", "release_manager")
    if "release_manager" in rule and "developer" in rule:
        return caller in ("developer", "release_manager")
    if "required role" in rule or "release_manager" in rule:
        return caller == "release_manager"
    return "`" + caller + "`" == rule


def test_every_endpoint_against_every_caller(rig: Rig) -> None:
    """A caller without permission gets 401, 403 or 404 and never anything else."""
    rig.setup()
    people: dict[str, TestClient] = {"nobody": TestClient(rig.app, base_url="http://opsee.test", raise_server_exceptions=False)}
    for name in ("viewer", "developer", "release_manager", "security_approver"):
        people[name] = rig.person(name, name).client
    people["stranger"] = rig.person("stranger", "release_manager", "security_approver", team="other").client
    people["administrator"] = rig.person("boss", admin=True).client
    for name in CALLERS[-4:]:
        people[name] = rig.token(name)

    release = rig.release()
    manager = rig.person("z", "release_manager")
    for environment in ("dev", "staging"):
        rig.promote(manager, release, environment)
    waiting = rig.promote(manager, release, "prod-sim")
    approval = rig.sql("SELECT id, policy_evaluation_id FROM approval_requests")[0]
    with rig.owner() as conn:
        incident = conn.execute("INSERT INTO incidents (service_id, environment_id, deployment_id, kind, severity, summary) VALUES (%s,%s,%s,"
                                "'deployment_failed','low','x') RETURNING id", (waiting["service_id"], waiting["environment_id"], waiting["id"])).fetchone()  # fmt: skip
        run = conn.execute("SELECT id FROM pipeline_runs").fetchone()
    assert incident
    assert run
    why = {"reason": "a reason that is long enough"}
    bodies: dict[str, Any] = {
        "/releases/{}/deployments": {"environment": "dev"}, "/releases/{}/resume": why, "/releases/{}/cancel": why, "/deployments/{}/cancel": why,
        "/deployments/{}/rollback": why, "/incidents/{}/resolve": {"resolution": "it was solved"}, "/policies/{}/versions": {"document": STANDARD},
        "/approvals/{}/decision": {**why, "decision": "approve", "digest": "sha256:0", "policy_evaluation_id": str(approval["policy_evaluation_id"])},
        "/incidents/{}/recovery-decisions": {**why, "decision": "hold"}, "/teams/{}/members/{}": {"roles": [], "github_login": "x"},
        "/policies/simulate": {"release_id": str(release["id"]), "environment": "dev", "document": STANDARD}, "/trusted-workflows/{}/revoke": why,
        "/trusted-workflows": {"workflow_path": "a/b/.github/workflows/c.yml", "commit_sha": "b" * 40}, "/notifications/{}/receipt": {"status": "sent", "channel": "t"},
        "/tokens": {"name": "tok", "scopes": ["releases:read"], "days": 1}, "/services/{}": {"runtime": "python"},
        "/services": {"slug": "new", "team": "shop", "github_repo_id": 9, "repo_full_name": "a/b", "image_repository": "ghcr.io/a/b", "runtime": "x",
                      "trusted_workflow": "a/b/.github/workflows/c.yml"},
        "/services/{}/environments/{}": {"policy": "standard@1", "gitops_path": "a/b.yaml", "argocd_app": "new", "health_url": "http://x.test/"},
    }  # fmt: skip
    ids = {"/releases": release["id"], "/deployments": waiting["id"], "/approvals": approval["id"], "/incidents": incident["id"], "/pipeline-runs": run["id"],
           "/services": "orders", "/tokens": uuid.uuid4(), "/notifications": uuid.uuid4(), "/trusted-workflows": "b" * 40}  # fmt: skip
    checked = 0
    for (method, path), (rule, _) in specified().items():
        if path in ("/webhooks/github", "/healthz", "/readyz", "/metrics") or path.startswith("/auth"):
            continue
        address = path
        if "{}" in path:
            fixed = {"/services/{}/environments/{}": "/services/orders/environments/dev", "/policies/{}/versions/{}": "/policies/standard/versions/1",
                     "/policies/{}/versions": "/policies/standard/versions", "/teams/{}/members/{}": "/teams/other/members/4242"}  # fmt: skip
            address = fixed.get(path) or path.replace("{}", str(ids["/" + path.split("/")[1]]))
        for name in sorted(CALLERS, key=lambda c: may(rule, c)):  # the refused ones first, so nothing has changed yet
            response = people[name].request(
                method, f"/api/v1{address}", json=bodies.get(path), headers={"Idempotency-Key": str(uuid.uuid4())}
            )
            code = response.json().get("code") if response.content else None
            context = f"{name}: {method} {address} -> {response.status_code} {code} (rule: {rule})"
            allowed = may(rule, name)
            if name == "nobody":
                assert response.status_code == 401, context
            elif not allowed:
                assert response.status_code in (403, 404), context
            elif name == "stranger" and "{}" in path and not path.startswith("/policies"):
                assert response.status_code == 404, context
            else:
                assert response.status_code not in (401, 403, 500), context
            checked += 1
    assert checked > 400


def test_an_n8n_token_can_approve_nothing(rig: Rig) -> None:
    """AC-7."""
    rig.setup()
    manager = rig.person("a", "release_manager")
    release = rig.release()
    rig.promote(manager, release, "dev")
    rig.promote(manager, release, "staging")
    rig.promote(manager, release, "prod-sim")
    approval = rig.sql("SELECT q.id, q.policy_evaluation_id FROM approval_requests q")[0]
    n8n = rig.token("releases:read", "approvals:read", "incidents:read", "notifications:receipt")
    assert len(n8n.get("/api/v1/approvals?status=pending").json()["items"]) == 1
    body = {
        "decision": "approve",
        "reason": "n8n thinks this is fine",
        "digest": release["digest"],
        "policy_evaluation_id": str(approval["policy_evaluation_id"]),
    }
    answer = n8n.post(f"/api/v1/approvals/{approval['id']}/decision", json=body, headers={"Idempotency-Key": "abcdefgh"})
    assert (answer.status_code, answer.json()["code"]) == (403, "user_session_required")
    assert rig.sql("SELECT actor_type, action FROM audit_events ORDER BY seq DESC LIMIT 1")[0] == {
        "actor_type": "token",
        "action": "access.refused",
    }


def test_sign_in_checks_state_pkce_and_membership(rig: Rig) -> None:
    rig.setup()
    rig.person("soham", "viewer", github_id=500)
    client = TestClient(rig.app, base_url="http://opsee.test", follow_redirects=False, raise_server_exceptions=False)

    def attempt(user: tuple[int, str], return_to: str = "/approvals", state: str | None = None) -> Any:
        rig.sign_in.user = user
        start = client.get("/api/v1/auth/login", params={"return_to": return_to})
        query = parse_qs(urlsplit(start.headers["location"]).query)
        answer = client.get("/api/v1/auth/callback", params={"code": "c", "state": state or query["state"][0]})
        if answer.status_code == 302:
            challenge = base64.urlsafe_b64encode(hashlib.sha256(rig.sign_in.verifier.encode()).digest()).rstrip(b"=").decode()
            assert challenge == query["code_challenge"][0]
        return answer

    assert attempt((999, "unknown")).status_code == 401
    assert rig.sql("SELECT actor_id FROM audit_events WHERE action = 'session.refused'") == [{"actor_id": "999"}]
    assert attempt((500, "soham"), state="forged").status_code == 401
    for bad in ("//evil.test", "https://evil.test", "/\\evil.test"):
        assert attempt((500, "soham"), bad).headers["location"] == "/"
    good = attempt((500, "renamed"))
    assert good.headers["location"] == "/approvals"
    cookie = next(c for c in good.headers.get_list("set-cookie") if c.startswith("opsee="))
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie

    me = client.get("/api/v1/auth/me").json()
    assert me["github_login"] == "renamed"
    assert client.post("/api/v1/auth/logout").json()["code"] == "csrf_failed"
    assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": me["csrf_token"]}).status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def test_sign_in_is_rate_limited(rig: Rig) -> None:
    client = TestClient(rig.app, base_url="http://opsee.test", follow_redirects=False, raise_server_exceptions=False)
    codes = [client.get("/api/v1/auth/callback").status_code for _ in range(12)]
    assert codes == [401] * 10 + [429] * 2


def test_changes_are_rate_limited(rig: Rig) -> None:
    rig.setup()
    person = rig.person("d", "developer")
    from opsee.access import RateLimit
    from opsee.errors import Problem

    limit = RateLimit(2)
    limit.record("x")
    limit.record("x")
    with pytest.raises(Problem) as found:
        limit.check("x")
    assert found.value.retry_after
    assert person.get("/auth/me")["demo_mode"] is False


def test_production_needs_a_recent_sign_in(rig: Rig) -> None:
    rig.setup()
    manager, second = rig.person("a", "release_manager"), rig.person("b", "release_manager")
    release = rig.release()
    rig.promote(manager, release, "dev")
    rig.promote(manager, release, "staging")
    waiting = rig.promote(manager, release, "prod-sim")
    with rig.owner() as conn:
        conn.execute("UPDATE user_sessions SET authenticated_at = now() - interval '2 hours'")
    assert rig.approve(second, waiting, 403)["code"] == "recent_sign_in_required"


def test_someone_who_leaves_is_out_at_once(rig: Rig) -> None:
    rig.setup()
    boss, leaver = rig.person("boss", admin=True), rig.person("leaver", "viewer")
    leaver.get("/auth/me")
    answer = boss.client.put(
        f"/api/v1/teams/shop/members/{leaver.github_id}", json={"roles": [], "github_login": "leaver", "is_active": False}
    )
    assert answer.status_code == 200
    leaver.get("/auth/me", 401)


def test_repeated_requests_are_answered_once(rig: Rig) -> None:
    rig.setup()
    manager = rig.person("a", "release_manager")
    release = rig.release()
    path = f"/releases/{release['id']}/deployments"
    first = manager.post(path, {"environment": "dev"}, 202, key="same-key-1")
    assert manager.post(path, {"environment": "dev"}, 202, key="same-key-1") == first
    assert manager.post(path, {"environment": "staging"}, 422, key="same-key-1")["code"] == "idempotency_key_reused"
    assert manager.client.post(f"/api/v1{path}", json={"environment": "dev"}).json()["code"] == "idempotency_key_missing"
    assert rig.sql("SELECT count(*) AS n FROM deployments")[0]["n"] == 1


def test_administration(rig: Rig) -> None:
    rig.setup()
    boss = rig.person("boss", admin=True)
    current = boss.client.get("/api/v1/services/orders")
    tag = {"If-Match": current.headers["etag"]}
    assert boss.client.patch("/api/v1/services/orders", json={"runtime": "python3"}).status_code == 428
    assert boss.client.patch("/api/v1/services/orders", json={"runtime": "python3"}, headers=tag).status_code == 200
    assert (
        boss.client.patch("/api/v1/services/orders", json={"runtime": "python4"}, headers=tag).json()["code"] == "version_conflict"
    )
    assert (
        boss.client.patch(
            "/api/v1/services/orders",
            json={"depends_on": ["nothing"]},
            headers={"If-Match": boss.client.get("/api/v1/services/orders").headers["etag"]},
        ).status_code
        == 422
    )

    new = {"slug": "payments", "team": "shop", "github_repo_id": 88, "repo_full_name": "a/payments", "image_repository": "ghcr.io/a/payments", "runtime": "py",
           "trusted_workflow": "a/b/.github/workflows/c.yml", "depends_on": ["orders"]}  # fmt: skip
    boss.post("/services", new, 201)
    boss.post("/services", new, 409)
    boss.post("/services", {**new, "slug": "other", "team": "nobody", "github_repo_id": 89}, 422)
    boss.post("/services", {**new, "slug": "third", "github_repo_id": 90, "image_repository": "docker.io/a/b"}, 422)
    place = {
        "policy": "standard@1",
        "gitops_path": "apps/payments-dev.yaml",
        "argocd_app": "payments-dev",
        "health_url": "http://p.test/",
    }

    def put(environment: str, body: dict[str, Any]) -> int:
        etag = boss.client.get("/api/v1/services/payments").headers["etag"]
        return boss.client.put(
            f"/api/v1/services/payments/environments/{environment}", json=body, headers={"If-Match": etag}
        ).status_code

    assert put("dev", place) == 200
    assert put("nowhere", place) == 422
    assert put("dev", {**place, "gitops_path": "../../etc/passwd.yaml"}) == 422
    assert put("dev", {**place, "gitops_path": "apps/orders-dev.yaml"}) == 409
    assert put("prod-sim", {**place, "argocd_app": "x-prod", "gitops_path": "a/c.yaml", "auto_promote": True}) == 422
    assert put("prod-sim", {**place, "argocd_app": "x-prod", "gitops_path": "a/c.yaml"}) == 200

    weaker = {**STANDARD, "release_policy": {**STANDARD["release_policy"], "critical_vulnerabilities": "allow"}}
    assert boss.post("/policies/standard/versions", {"document": weaker}, 422)["code"] == "policy_invalid"
    boss.post("/policies/other-name/versions", {"document": STANDARD}, 422)
    boss.post("/policies/standard/versions", {"document": STANDARD}, 409)
    stricter = {**STANDARD, "release_policy": {**STANDARD["release_policy"], "high_vulnerabilities": "block"}}
    assert boss.post("/policies/standard/versions", {"document": stricter}, 201)["version"] == 2
    assert boss.get("/policies/standard/versions/2")["document"] == stricter
    boss.get("/policies/standard/versions/9", 404)

    release = rig.release(scan={"high": 1})
    developer = rig.person("d", "developer")
    question = {"release_id": str(release["id"]), "environment": "dev", "document": stricter}
    assert developer.post("/policies/simulate", question)["outcome"] == "deny"
    developer.post("/policies/simulate", {**question, "environment": "nope"}, 422)

    listed = boss.get("/trusted-workflows")["items"]
    revoked = boss.post(f"/trusted-workflows/{listed[0]['commit_sha']}/revoke", {"reason": "it had a mistake in it"})
    assert [r["number"] for r in revoked["affected_releases"]] == [1]
    boss.post(f"/trusted-workflows/{listed[0]['commit_sha']}/revoke", {"reason": "it had a mistake in it"}, 404)
    boss.post("/trusted-workflows", {k: listed[0][k] for k in ("workflow_path", "commit_sha")}, 409)

    token = boss.post("/tokens", {"name": "n8n", "scopes": ["releases:read"], "days": 30}, 201)
    outside = TestClient(rig.app, base_url="http://opsee.test", headers={"Authorization": f"Bearer {token['token']}"})
    assert outside.get("/api/v1/releases").status_code == 200
    assert boss.client.delete(f"/api/v1/tokens/{token['id']}").status_code == 204
    assert outside.get("/api/v1/releases").status_code == 401
    assert boss.client.delete(f"/api/v1/tokens/{uuid.uuid4()}").status_code == 404
    assert token["token"] not in str(rig.sql("SELECT * FROM api_tokens")) + str(rig.sql("SELECT * FROM audit_events"))
    assert boss.get("/teams")["items"][0]["slug"] == "shop"


def test_lists_and_pages(rig: Rig) -> None:
    rig.setup()
    viewer = rig.person("v", "viewer")
    for _ in range(5):
        rig.release()
    seen, cursor = [], ""
    while True:
        page = viewer.get(f"/releases?limit=2{cursor}")
        seen += [r["number"] for r in page["items"]]
        if not page["next_cursor"]:
            break
        cursor = f"&cursor={page['next_cursor']}"
    assert seen == [5, 4, 3, 2, 1]
    viewer.get("/releases?cursor=nonsense", 422)
    assert viewer.get("/releases?status=blocked&service=orders&environment=dev")["items"] == []
    assert viewer.get("/incidents?state=open")["items"] == viewer.get("/incidents?state=closed")["items"] == []
    first = viewer.get("/audit-events?limit=3&action=release.created")
    assert len(first["items"]) == 3
    assert viewer.get(f"/audit-events?before={first['next_before']}&action=release.created")["items"]
    viewer.get(f"/releases/{uuid.uuid4()}", 404)
    viewer.get("/releases/not-an-id", 422)
    viewer.get("/nothing-here", 404)


def test_operations_and_headers(rig: Rig) -> None:
    client = TestClient(rig.app, base_url="http://opsee.test", raise_server_exceptions=False)
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz")
    assert ready.json() == {"status": "ready"}
    assert "default-src 'none'" in ready.headers["content-security-policy"]
    assert client.get("/metrics").status_code == 404  # served on its own port only
    with rig.owner() as conn:
        conn.execute("DELETE FROM schema_migrations WHERE name LIKE '0002%'")
    assert client.get("/readyz").status_code == 503
    problem = client.get("/api/v1/releases")
    assert problem.headers["content-type"] == "application/problem+json"
    assert problem.json()["correlation_id"] == problem.headers["x-correlation-id"]
    rig.ctx.pool.close()
    down = client.get("/readyz")
    assert down.status_code in (500, 503)
    assert "Traceback" not in down.text


def test_receipts(rig: Rig) -> None:
    rig.setup()
    rig.release(scan={"critical": 1})
    n8n = rig.token("notifications:receipt")
    message = rig.sql("SELECT id FROM notifications")[0]["id"]
    assert n8n.post(f"/api/v1/notifications/{message}/receipt", json={"status": "sent", "channel": "test"}).status_code == 204
    assert n8n.post(f"/api/v1/notifications/{uuid.uuid4()}/receipt", json={"status": "sent", "channel": "test"}).status_code == 404
    assert rig.sql("SELECT receipt->>'channel' AS c FROM notifications")[0]["c"] == "test"
