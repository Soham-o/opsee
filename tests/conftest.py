"""A complete OP.see on a real PostgreSQL with the real job queue. Only outside systems are replaced."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import hashlib
import json
import os
import pathlib
import threading
import uuid
from collections.abc import Iterator
from typing import Any

import httpx2
import procrastinate
import psycopg
import pytest
import yaml
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from opsee import access, cli, registry
from opsee.api import create_app
from opsee.config import Settings
from opsee.core import Actor, Context
from opsee.db import Row, many, maybe, one, open_pool
from opsee.errors import TemporaryFailure
from opsee.ports import AppState, GitOpsFile, Job, Probe, Proof, Run
from opsee.worker import JOBS, ProcrastinateQueue, run_job
from opsee.worker import create_app as create_jobs

WORKFLOW = "Soham-o/opsee-workflows/.github/workflows/release-build.yml"
TRUSTED = "a" * 40
READER_KEY, DEPLOYER_KEY = "reader-test-value", "deployer-test-value"
POLICIES = pathlib.Path(__file__).parents[1] / "config/policies"
STANDARD: dict[str, Any] = yaml.safe_load((POLICIES / "standard.yaml").read_text(encoding="utf-8"))
DEMONSTRATION: dict[str, Any] = yaml.safe_load((POLICIES / "demonstration.yaml").read_text(encoding="utf-8"))


class World:
    """The outside world, as simple state that a test changes."""

    def __init__(self) -> None:
        self.runs: dict[int, Run] = {}
        self.images: dict[str, str] = {}
        self.scans: dict[str, dict[str, Any]] = {}
        self.proofs: dict[str, list[Proof]] = {}
        self.files: dict[str, str | None] = {}
        self.commits: list[dict[str, str]] = []
        self.running: dict[str, str] = {}
        self.unhealthy: set[str] = set()
        self.erroring: set[str] = set()
        self.not_syncing = False
        self.down: set[str] = set()
        self.sent: list[dict[str, Any]] = []
        self.crash_after_commit = False
        self.scan_calls = 0
        self.lock = threading.Lock()

    def _up(self, name: str) -> None:
        if name in self.down:
            raise TemporaryFailure(f"{name} is down")

    # GitHub and registry
    def run(self, repository: str, run_id: int) -> Run:
        self._up("github")
        return self.runs[run_id]

    def runs_since(self, repository: str, cursor: str | None) -> tuple[list[int], str]:
        self._up("github")
        return sorted(self.runs), dt.datetime.now(dt.UTC).isoformat()

    # Evidence
    def verify(self, service: Row, artifact: Row, trusted_commits: Any) -> list[Proof]:
        self._up("attestations")
        return self.proofs.get(artifact["digest"], good_proofs())

    def scan(self, image: str, digest: str) -> Proof:
        self._up("scanner")
        self.scan_calls += 1
        summary = {
            "critical": 0,
            "high": 0,
            "medium": 0,
            "low": 0,
            "unknown": 0,
            "needs_attention": [],
            **self.scans.get(digest, {}),
        }
        return Proof("vulnerability_scan", "verified", summary, json.dumps(summary).encode(), "opsee-trivy", "test", "today")

    # GitOps
    def read(self, path: str) -> GitOpsFile:
        self._up("gitops")
        return GitOpsFile(self.files.get(path), "blob")

    def find_commit(self, path: str, deployment_id: str) -> str | None:
        self._up("gitops")
        return next((c["sha"] for c in self.commits if f"Opsee-Deployment-Id: {deployment_id}" in c["message"].splitlines()), None)

    def write_digest(self, path: str, image: str, digest: str, message: str) -> str:
        self._up("gitops")
        with self.lock:
            sha = hashlib.sha1(f"{len(self.commits)}{message}".encode(), usedforsecurity=False).hexdigest()
            self.commits.append({"sha": sha, "path": path, "digest": digest, "message": message})
            self.files[path] = digest
        if not self.not_syncing:
            self.running[path] = f"{image}@{digest}"
        if self.crash_after_commit:
            self.crash_after_commit = False
            raise KeyboardInterrupt("the worker was killed")
        return sha

    # Cluster
    def state(self, app: str) -> AppState:
        self._up("argocd")
        image = self.running.get(f"apps/{app}.yaml", "")
        return AppState(True, "Healthy", "f" * 40, (image,) if image else ())

    def send(self, event_id: str, body: bytes) -> None:
        self._up("n8n")
        self.sent.append(json.loads(body))


class Registry:
    def __init__(self, world: World) -> None:
        self.world = world

    def digest(self, image: str, tag: str) -> str | None:
        self.world._up("registry")
        return self.world.images.get(f"{image}:{tag}")


class Health:
    def __init__(self, world: World) -> None:
        self.world = world

    def check(self, url: str) -> Probe:
        app = url.split("//")[1].split(".")[0]
        digest = (self.world.files.get(f"apps/{app}.yaml")) or ""
        ok = digest not in self.world.unhealthy
        return Probe("http", ok, {"status": 200 if ok else 500})


class Metrics:
    def __init__(self, world: World) -> None:
        self.world = world

    def check(self, service: str, environment: str, digest: str, since: dt.datetime) -> list[Probe]:
        self.world._up("prometheus")
        running = self.world.files.get(f"apps/{service}-{environment}.yaml")
        return [Probe("metric", running not in self.world.erroring, {"error_rate": 0.0})]


def good_proofs() -> list[Proof]:
    facts: dict[str, dict[str, Any]] = {
        "provenance": {"signer_commit": TRUSTED}, "sbom": {"components": 40}, "test_report": {"tests": 20, "skipped": 0},
        "secret_scan": {"count": 0}, "config_scan": {"high": 0},
    }  # fmt: skip
    return [Proof(k, "verified", v, b"{}", "gh-attestation", "test") for k, v in facts.items()]


@dataclasses.dataclass
class Person:
    client: TestClient
    id: str
    github_id: int

    def get(self, path: str, status: int = 200, **kwargs: Any) -> Any:
        response = self.client.get(f"/api/v1{path}", **kwargs)
        assert response.status_code == status, response.text
        return response.json()

    def post(self, path: str, body: Any = None, status: int | None = None, key: str | None = None) -> Any:
        response = self.client.post(f"/api/v1{path}", json=body, headers={"Idempotency-Key": key or str(uuid.uuid4())})
        if status is None:
            assert response.status_code < 300, response.text
        else:
            assert response.status_code == status, response.text
        return response.json() if response.content else None


class SignIn:
    """Stands in for GitHub's sign-in pages."""

    user = (0, "")
    verifier = ""

    def address(self, state: str, challenge: str, callback: str) -> str:
        return f"https://github.test/authorize?state={state}&code_challenge={challenge}"

    def identity(self, code: str, verifier: str, callback: str) -> tuple[int, str]:
        self.verifier = verifier
        return self.user


class Rig:
    """OP.see plus its people. `run()` works through the queue in this process, like one worker."""

    def __init__(self, dsn: str) -> None:
        self.world = World()
        self.dsn = dsn
        self.jobs = create_jobs(procrastinate.SyncPsycopgConnector(conninfo=dsn), lambda: self.ctx)
        self.settings = Settings(database_url=dsn, secure_cookies=False, reader_webhook_secret=READER_KEY, deployer_webhook_secret=DEPLOYER_KEY,
                                 health_window_seconds=0, poll_seconds=0, evidence_attempts=3, notification_attempts=3, changes_per_minute=100_000,
                                 public_url="http://opsee.test")  # fmt: skip
        self.ctx = Context(self.settings, open_pool(dsn, size=16, role="opsee_app"), ProcrastinateQueue(self.jobs), self.world, Registry(self.world),
                           self.world, self.world, self.world, self.world, Health(self.world), Metrics(self.world), self.world)  # fmt: skip
        self.sign_in = SignIn()
        self.app = create_app(self.ctx, self.sign_in)  # type: ignore[arg-type]
        self._next = 1000

    def settings_change(self, **values: Any) -> None:
        self.ctx.settings = self.settings = self.settings.model_copy(update=values)

    def owner(self) -> psycopg.Connection[Row]:
        return psycopg.connect(self.dsn, row_factory=dict_row, autocommit=True)

    def sql(self, text: str, *args: Any) -> list[Row]:
        with self.ctx.tx() as conn:
            return many(conn, text, *args)

    def person(self, login: str, *roles: str, github_id: int | None = None, admin: bool = False, team: str = "shop") -> Person:
        self._next += 1
        number = github_id or self._next
        with self.owner() as conn:
            registry.set_member(conn, team, number, login, list(roles), True, Actor("system", "test"))
            user = one(conn, "UPDATE users SET is_platform_admin = %s WHERE github_user_id = %s RETURNING id", admin, number)
            value, csrf = access.create_session(conn, user["id"])
        client = TestClient(self.app, base_url="http://opsee.test", raise_server_exceptions=False, follow_redirects=False)
        client.cookies.set("opsee", value)
        client.headers["X-CSRF-Token"] = csrf
        return Person(client, str(user["id"]), number)

    def token(self, *scopes: str) -> TestClient:
        with self.owner() as conn:
            admin = maybe(conn, "SELECT id FROM users LIMIT 1")
            assert admin
            _, value = access.issue_token(conn, f"n8n-{uuid.uuid4().hex[:8]}", list(scopes), 30, Actor("user", str(admin["id"])))
        return TestClient(
            self.app, base_url="http://opsee.test", headers={"Authorization": f"Bearer {value}"}, raise_server_exceptions=False
        )

    def setup(self, policy: dict[str, Any] = STANDARD, *, service: str = "orders", repo_id: int = 77, environments: tuple[str, ...] = ("dev", "staging", "prod-sim"),
              auto: bool = False) -> None:  # fmt: skip
        with self.owner() as conn:
            admin = one(conn, "INSERT INTO users (github_user_id, github_login, is_platform_admin) VALUES (1, 'root', true)"
                        " ON CONFLICT (github_user_id) DO UPDATE SET is_platform_admin = true RETURNING id")  # fmt: skip
            actor = Actor("user", str(admin["id"]))
            conn.execute("INSERT INTO teams (slug, name) VALUES ('shop', 'Shop') ON CONFLICT DO NOTHING")
            found = maybe(
                conn,
                "SELECT max(version) AS v FROM policy_versions WHERE name = %s AND content_sha256 = %s",
                policy["name"],
                registry_hash(policy),
            )
            version = (
                found["v"] if found and found["v"] else registry.publish_policy(conn, policy["name"], policy, actor)["version"]
            )
            if not maybe(conn, "SELECT 1 AS x FROM trusted_workflow_versions"):
                registry.trust(conn, registry.Workflow(workflow_path=WORKFLOW, commit_sha=TRUSTED), actor)
            if not maybe(conn, "SELECT 1 AS x FROM services WHERE slug = %s", service):
                registry.create_service(conn, registry.NewService(slug=service, team="shop", github_repo_id=repo_id, repo_full_name=f"Soham-o/opsee-demo-{service}",
                                        image_repository=f"ghcr.io/soham-o/opsee-demo-{service}", runtime="python", trusted_workflow=WORKFLOW), actor)  # fmt: skip
            for name in environments:
                registry.set_environment(conn, service, name, registry.Place(policy=f"{policy['name']}@{version}", gitops_path=f"apps/{service}-{name}.yaml",
                                         argocd_app=f"{service}-{name}", health_url=f"http://{service}-{name}.test/readyz", auto_promote=auto and name == "dev"), actor)  # fmt: skip

    def build(self, *, repo_id: int = 77, service: str = "orders", author: int = 500, scan: dict[str, Any] | None = None, proofs: list[Proof] | None = None,
              **changes: Any) -> tuple[Run, str]:  # fmt: skip
        """GitHub finishes a run and an image is in the registry. OP.see has not heard about it yet."""
        self._next += 1
        sha = hashlib.sha1(str(self._next).encode(), usedforsecurity=False).hexdigest()
        digest = "sha256:" + hashlib.sha256(sha.encode()).hexdigest()
        now = dt.datetime.now(dt.UTC)
        base = Run(id=self._next, attempt=1, repository_id=repo_id, workflow_path=".github/workflows/ci.yml", event="push", head_branch="main",
                   head_sha=sha, status="completed", conclusion="success", author_id=author, called_workflows=((WORKFLOW, TRUSTED),),
                   started_at=now - dt.timedelta(minutes=3), completed_at=now, jobs=(Job(self._next * 10, "build / test", "success"),))  # fmt: skip
        run = dataclasses.replace(base, **changes)
        self.world.runs[run.id] = run
        self.world.images[f"ghcr.io/soham-o/opsee-demo-{service}:sha-{sha}"] = digest
        if scan:
            self.world.scans[digest] = scan
        if proofs is not None:
            self.world.proofs[digest] = proofs
        return run, digest

    def release(self, **kwargs: Any) -> Row:
        """A finished build that OP.see has fully judged."""
        run, digest = self.build(**kwargs)
        with self.ctx.tx() as conn:
            self.ctx.queue.enqueue(conn, "ingest_run", key=None, repository_id=run.repository_id, run_id=run.id)
        self.run()
        return self.sql(
            "SELECT r.*, r.status::text AS status, a.digest FROM releases r JOIN artifacts a ON a.id = r.artifact_id WHERE a.digest = %s",
            digest,
        )[0]

    def status(self, release: Row) -> str:
        return str(self.sql("SELECT status::text FROM releases WHERE id = %s", release["id"])[0]["status"])

    def deployment(self, deployment_id: Any) -> Row:
        return self.sql("SELECT *, status::text AS status FROM deployments WHERE id = %s", deployment_id)[0]

    def take(self) -> Row | None:
        with self.owner() as conn:
            return maybe(conn, "UPDATE procrastinate_jobs SET status = 'doing' WHERE id = (SELECT id FROM procrastinate_jobs WHERE status = 'todo'"
                         " AND task_name = ANY(%s) ORDER BY scheduled_at NULLS FIRST, id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id, task_name, args",
                         list(JOBS))  # fmt: skip

    def finish(self, job: Row, status: str = "succeeded") -> None:
        with self.owner() as conn:
            conn.execute("UPDATE procrastinate_jobs SET status = %s::procrastinate_job_status WHERE id = %s", (status, job["id"]))

    def run(self, limit: int = 300) -> list[str]:
        """Works until nothing is left. Delays are skipped: a delayed job simply runs next."""
        done: list[str] = []
        for _ in range(limit):
            job = self.take()
            if job is None:
                return done
            try:
                run_job(self.ctx, job["task_name"], job["args"])
            except KeyboardInterrupt:  # the worker died: its job stays "doing" and nobody finishes it
                self.finish(job, "failed")
                raise
            except Exception:
                self.finish(job, "failed")
                raise
            self.finish(job)
            done.append(job["task_name"])
        raise AssertionError(f"the queue never became empty: {done[-10:]}")

    def job(self, name: str, **args: Any) -> Any:
        return run_job(self.ctx, name, args)

    def promote(self, who: Person, release: Row, environment: str) -> Row:
        made = who.post(f"/releases/{release['id']}/deployments", {"environment": environment}, 202)
        self.run()
        return self.deployment(made["id"])

    def approve(
        self, who: Person, deployment: Row, status: int = 200, decision: str = "approve", kind: str = "production_promotion"
    ) -> Any:
        found = self.sql("SELECT q.*, a.digest FROM approval_requests q JOIN artifacts a ON a.id = q.artifact_id WHERE q.deployment_id = %s"
                         " AND q.kind = %s::approval_kind ORDER BY requested_at DESC LIMIT 1", deployment["id"], kind)[0]  # fmt: skip
        return who.post(f"/approvals/{found['id']}/decision", {"decision": decision, "reason": "checked the staging results", "digest": found["digest"],
                        "policy_evaluation_id": str(found["policy_evaluation_id"])}, status)  # fmt: skip

    def to_production(self, who: Person, release: Row) -> Row:
        for environment in ("dev", "staging"):
            assert self.promote(who, release, environment)["status"] == "succeeded"
        made = self.promote(who, release, "prod-sim")
        if made["status"] == "awaiting_approval":
            self.approve(who, made)
            self.run()
        return self.deployment(made["id"])


def registry_hash(policy: dict[str, Any]) -> str:
    from opsee.domain.policy import content_hash

    return content_hash(policy)


@pytest.fixture(scope="session")
def template() -> str:
    """One migrated database per session. Each test gets a copy, which takes a few milliseconds."""
    name = f"opsee_template_{os.getpid()}"
    with psycopg.connect("dbname=postgres", autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')
    cli.do_migrate(Settings(database_url=f"dbname={name}"))
    return name


@contextlib.contextmanager
def fresh(template: str) -> Iterator[Rig]:
    name = f"opsee_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect("dbname=postgres", autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
    made = Rig(f"dbname={name}")
    with made.jobs.open():
        yield made
    made.ctx.pool.close()
    with psycopg.connect("dbname=postgres", autocommit=True) as conn:
        conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.fixture
def rig(template: str) -> Iterator[Rig]:
    with fresh(template) as made:
        yield made


def transport(handler: Any) -> httpx2.MockTransport:
    return httpx2.MockTransport(handler)
