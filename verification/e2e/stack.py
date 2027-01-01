"""Everything together on one computer: a real cluster, real Argo CD, real PostgreSQL, real OP.see processes.

Replaced: GitHub and GHCR (`fake_github.py`), and the results of `gh` and Trivy (small scripts that read files), because
no signed image exists yet and the vulnerability database cannot be reached from the test computer. Argo CD's own
programs run as processes instead of pods, because their image could not be downloaded here.

Needs: a running cluster (KUBECONFIG), TOOLS with kubectl, argocd, helm and prometheus, PostgreSQL, Redis, Docker, and
the two demo images in Docker as opsee-build:payments and opsee-build:orders.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any

import httpx2
import psycopg
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from psycopg.rows import dict_row

ROOT = pathlib.Path(__file__).parents[2]
TOOLS = pathlib.Path(os.environ.get("TOOLS", "/home/claude/rig/bin"))
WORKFLOW = "Soham-o/opsee-workflows/.github/workflows/release-build.yml"
TRUSTED = "a" * 40
CTR = [str(TOOLS / "k3s"), "ctr", "-n", "k8s.io"]
PORTS = {
    "payments": {"dev": 30081, "staging": 30082, "prod-sim": 30083},
    "orders": {"dev": 30091, "staging": 30092, "prod-sim": 30093},
}
GH = """#!/usr/bin/env python3
import json, os, sys
image, kind = sys.argv[3], sys.argv[sys.argv.index("--predicate-type") + 1]
if "--signer-workflow" not in sys.argv:  # the real gh refuses evidence from a reusable workflow then
    sys.exit("verifying with issuer")
found = json.load(open(os.path.join({folder!r}, image.split("@sha256:")[1] + ".json")))["attestations"].get(kind)
if not found:
    sys.exit("no attestations found")
print(json.dumps(found))
"""
TRIVY = """#!/usr/bin/env python3
import json, os, sys
if os.path.exists(os.path.join({folder!r}, "scanner-down")):
    sys.exit("database unavailable")
if "--version" in sys.argv:
    print(json.dumps({{"Version": "stand-in"}})); sys.exit()
image = sys.argv[-1]
report = json.load(open(os.path.join({folder!r}, image.split("@sha256:")[1] + ".json")))["scan"]
json.dump({{**report, "ArtifactName": image}}, open(sys.argv[sys.argv.index("--output") + 1], "w"))
"""


def run(*command: str, stdin: str | None = None, ok: bool = True, **env: str) -> str:
    done = subprocess.run(command, input=stdin, capture_output=True, text=True, check=False, env={**os.environ, **env})
    if ok and done.returncode:
        raise RuntimeError(f"{' '.join(command)[:200]}\n{done.stdout[-1500:]}\n{done.stderr[-1500:]}")
    return done.stdout.strip()


def kubectl(*command: str, stdin: str | None = None, ok: bool = True) -> str:
    return run(str(TOOLS / "kubectl"), *command, stdin=stdin, ok=ok)


def wait(what: str, check: Callable[[], Any], seconds: float = 120) -> Any:
    deadline = time.monotonic() + seconds
    last: Any = None
    while time.monotonic() < deadline:
        try:
            last = check()
        except (OSError, httpx2.HTTPError, RuntimeError, psycopg.Error, KeyError) as error:
            last = None if isinstance(error, KeyError) else repr(error)[:300]
        else:
            if last:
                return last
        time.sleep(0.5)
    raise AssertionError(f"{what} did not happen within {seconds:.0f} s (last: {last})")


class Person:
    def __init__(self, stack: Stack, login: str, github_id: int) -> None:
        from opsee.access import create_session

        self.login, self.github_id = login, github_id
        with stack.db() as conn:
            user = conn.execute("SELECT id FROM users WHERE github_user_id = %s", (github_id,)).fetchone()
            assert user
            value, csrf = create_session(conn, user["id"])
        self.http = httpx2.Client(
            base_url=stack.url + "/api/v1", headers={"Cookie": f"opsee={value}", "X-CSRF-Token": csrf}, timeout=30
        )

    def get(self, path: str) -> Any:
        answer = self.http.get(path)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def post(self, path: str, body: Any = None, status: tuple[int, ...] = (200, 201, 202)) -> Any:
        answer = self.http.post(path, json=body, headers={"Idempotency-Key": str(uuid.uuid4())})
        assert answer.status_code in status, answer.text
        return answer.json()


class Stack:
    def __init__(self, folder: pathlib.Path, *, metrics: bool = False, n8n: tuple[str, str] | None = None, **settings: str) -> None:
        self.folder, self.processes, self.metrics = folder, {}, metrics
        self.tracing = (TOOLS / "jaeger").exists()
        self.name = f"opsee_e2e_{os.getpid()}"
        self.url, self.github = "http://127.0.0.1:9180", "http://127.0.0.1:9300"
        self.number = int(time.time())
        self.state: dict[str, Any] = {"runs": [], "images": {}, "author": 900}
        self.settings = {"sync_timeout_seconds": "90", "health_window_seconds": "15", "poll_seconds": "1", **settings}
        if n8n:
            self.settings |= {"n8n_url": n8n[0], "n8n_event_secret": n8n[1]}
        self.people: dict[str, Person] = {}

    # --- Parts ---

    def start(self, name: str, *command: str, **env: str) -> None:
        log = open(self.folder / f"{name}.log", "ab")
        self.processes[name] = subprocess.Popen(command, stdout=log, stderr=log, env={**os.environ, **env}, start_new_session=True)

    def stop(self, name: str, how: int = signal.SIGTERM) -> None:
        process = self.processes.pop(name)
        process.send_signal(how)
        process.wait(timeout=60)

    def db(self) -> psycopg.Connection[dict[str, Any]]:
        return psycopg.connect(f"dbname={self.name}", row_factory=dict_row, autocommit=True)

    def sql(self, text: str, *args: Any) -> list[dict[str, Any]]:
        with self.db() as conn:
            return conn.execute(text, args).fetchall()

    def save(self) -> None:
        new = self.folder / "state.new"
        new.write_text(json.dumps(self.state), encoding="utf-8")
        new.rename(self.folder / "state.json")

    def up(self) -> Stack:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "evidence").mkdir(exist_ok=True)
        (self.folder / "bin").mkdir(exist_ok=True)
        for name, text in (("gh", GH), ("trivy", TRIVY)):
            path = self.folder / "bin" / name
            path.write_text(text.format(folder=str(self.folder / "evidence")), encoding="utf-8")
            path.chmod(0o755)
        self.save()
        self.make_gitops()
        self.start("github", sys.executable, str(pathlib.Path(__file__).with_name("fake_github.py")), "9300", str(self.folder))
        self.prepare_cluster()
        self.start_argocd()
        if self.metrics:
            self.start_prometheus()
        if self.tracing:
            self.start("jaeger", str(TOOLS / "jaeger"))
            self.settings["otlp_endpoint"] = "http://127.0.0.1:4318"
        self.start_opsee()
        return self

    def down(self) -> None:
        for name in list(self.processes):
            try:
                self.stop(name)
            except subprocess.TimeoutExpired:
                self.processes.pop(name, None)
        kubectl("delete", "applications.argoproj.io", "--all", "-n", "argocd", "--wait=false", ok=False)
        kubectl("delete", "namespace", "dev", "staging", "prod-sim", "--wait=true", "--timeout=90s", ok=False)
        with psycopg.connect("dbname=postgres", autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')

    def make_gitops(self) -> None:
        work, bare = self.folder / "work", self.folder / "Soham-o/opsee-gitops.git"
        shutil.copytree(ROOT / "repos/opsee-gitops", work)
        for file in (work / "argocd").glob("*.yaml"):  # the only change: where the repository is
            file.write_text(file.read_text(encoding="utf-8").replace("https://github.com/", f"{self.github}/"), encoding="utf-8")
        identity = ("-c", "user.name=test", "-c", "user.email=none")
        run("git", "init", "-q", "-b", "main", str(work))
        run("git", "-C", str(work), "add", "-A")
        run("git", "-C", str(work), *identity, "commit", "-qm", "Start")
        run("git", "clone", "-q", "--bare", str(work), str(bare))

    def prepare_cluster(self) -> None:
        argo = self.folder / "work"
        wanted = {
            "CustomResourceDefinition",
            "ConfigMap",
            "Secret",
            "ServiceAccount",
            "Role",
            "RoleBinding",
            "ClusterRole",
            "ClusterRoleBinding",
        }
        install = [
            d
            for d in yaml.safe_load_all((TOOLS.parent / "dl/argocd-install.yaml").read_text(encoding="utf-8"))
            if d and d["kind"] in wanted
        ]
        kubectl("apply", "-f", "-", stdin="apiVersion: v1\nkind: Namespace\nmetadata: { name: argocd }\n")
        kubectl("apply", "--server-side", "--force-conflicts", "-n", "argocd", "-f", "-", stdin=yaml.safe_dump_all(install))
        # Right after they are created they have no status yet, and then `kubectl wait` ends with an error instead of waiting.
        names = ("crd/applications.argoproj.io", "crd/appprojects.argoproj.io")
        wait("Argo CD's types", lambda: kubectl("wait", "--for=condition=Established", *names, "--timeout=5s"), 60)
        for file in (
            "cluster/namespaces.yaml",
            "cluster/admission.yaml",
            "argocd/settings.yaml",
            "argocd/projects.yaml",
            "argocd/applications.yaml",
        ):
            wait(file, lambda f=file: kubectl("apply", "-f", str(argo / f)), 60)
        kubectl(
            "patch",
            "configmap",
            "argocd-cm",
            "-n",
            "argocd",
            "--type=merge",
            "-p",
            json.dumps({"data": {"timeout.reconciliation": "5s"}}),
        )

    def start_argocd(self) -> None:
        kube, argocd = os.environ["KUBECONFIG"], str(TOOLS / "argocd")
        common = {
            "ARGOCD_GPG_ENABLED": "false",
            "ARGOCD_FAKE_IN_CLUSTER": "true",
            "PATH": f"{TOOLS}:{os.environ['PATH']}",
            "HOME": str(self.folder),
        }
        self.start("redis", "redis-server", "--port", "9379", "--save", "", "--bind", "127.0.0.1")
        self.start(
            "argocd-repo",
            argocd,
            "--port",
            "9381",
            "--metrics-port",
            "9382",
            "--redis",
            "127.0.0.1:9379",
            "--disable-tls",
            "--client-ca-path",
            "",
            ARGOCD_BINARY_NAME="argocd-repo-server",
            **common,
        )
        self.start("argocd-controller", argocd, "--kubeconfig", kube, "--namespace", "argocd", "--repo-server", "127.0.0.1:9381", "--repo-server-plaintext", "--redis",
                   "127.0.0.1:9379", "--app-resync", "5", "--metrics-port", "9383", ARGOCD_BINARY_NAME="argocd-application-controller", **common)  # fmt: skip
        self.start("argocd-server", argocd, "--kubeconfig", kube, "--namespace", "argocd", "--repo-server", "127.0.0.1:9381", "--repo-server-plaintext", "--redis",
                   "127.0.0.1:9379", "--insecure", "--port", "9384", "--metrics-port", "9385", ARGOCD_BINARY_NAME="argocd-server", **common)  # fmt: skip
        wait("Argo CD", lambda: urllib.request.urlopen("http://127.0.0.1:9384/healthz").status == 200)
        first = kubectl("get", "secret", "argocd-initial-admin-secret", "-n", "argocd", "-o", "jsonpath={.data.password}", ok=False)
        import base64

        cli = ("--server", "127.0.0.1:9384", "--plaintext", "--config", str(self.folder / "argocd.config"))
        run(
            argocd,
            "login",
            "127.0.0.1:9384",
            "--plaintext",
            "--username",
            "admin",
            "--password",
            base64.b64decode(first).decode(),
            "--config",
            str(self.folder / "argocd.config"),
        )
        self.argo_token = run(argocd, "account", "generate-token", "--account", "opsee", *cli)

    def start_prometheus(self) -> None:
        config = yaml.safe_load((ROOT / "observability/prometheus/prometheus.yaml").read_text(encoding="utf-8"))
        config["global"]["scrape_interval"] = "2s"
        config["global"]["evaluation_interval"] = "2s"
        config.pop("alerting", None)
        for job in config["scrape_configs"]:
            if job["job_name"] == "demo-services":
                job["kubernetes_sd_configs"][0]["kubeconfig_file"] = os.environ["KUBECONFIG"]
            if job["job_name"] == "opsee":
                job["static_configs"] = [
                    {"targets": ["127.0.0.1:9181"], "labels": {"component": "api"}},
                    {"targets": ["127.0.0.1:9182"], "labels": {"component": "worker"}},
                ]
        shutil.copy(ROOT / "observability/prometheus/alerts.yaml", self.folder / "alerts.yaml")
        (self.folder / "prometheus.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
        self.start(
            "prometheus",
            str(TOOLS / "prometheus"),
            f"--config.file={self.folder}/prometheus.yaml",
            f"--storage.tsdb.path={self.folder}/tsdb",
            "--web.listen-address=127.0.0.1:9190",
        )
        wait("Prometheus", lambda: urllib.request.urlopen("http://127.0.0.1:9190/-/ready").status == 200)
        self.settings["prometheus_url"] = "http://127.0.0.1:9190"

    def environment(self) -> dict[str, str]:
        key = self.folder / "app-key"
        if not key.exists():
            made = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            key.write_bytes(
                made.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            )
            (self.folder / "argo-token").write_text(self.argo_token, encoding="utf-8")
        values = {"database_url": f"dbname={self.name}", "secure_cookies": "false", "public_url": self.url, "github_api_url": self.github, "registry_url": self.github,
                  "reader_app_id": "1", "reader_app_key_file": str(key), "deployer_app_id": "2", "deployer_app_key_file": str(key), "argocd_url": "http://127.0.0.1:9384",
                  "argocd_token_file": str(self.folder / "argo-token"), "allow_private_health": "true", "trivy_cache": str(self.folder), **self.settings}  # fmt: skip
        return {
            "PYTHONPATH": str(ROOT / "src"),
            "PATH": f"{self.folder}/bin:{os.environ['PATH']}",
            **{f"OPSEE_{k.upper()}": v for k, v in values.items()},
        }

    def opsee(self, *command: str) -> str:
        return run(sys.executable, "-m", "opsee.cli", *command, **self.environment())

    def start_opsee(self) -> None:
        with psycopg.connect("dbname=postgres", autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
            conn.execute(f'CREATE DATABASE "{self.name}"')
        policies = [
            yaml.safe_load((ROOT / f"config/policies/{n}.yaml").read_text(encoding="utf-8")) for n in ("standard", "demonstration")
        ]
        services = [{"slug": s, "team": "shop", "github_repo_id": i, "repo_full_name": f"Soham-o/opsee-demo-{s}", "image_repository": f"ghcr.io/soham-o/opsee-demo-{s}",
                     "runtime": "python", "trusted_workflow": WORKFLOW, "depends_on": ["payments"] if s == "orders" else [],
                     "environments": {e: {"policy": "standard@1", "gitops_path": f"apps/{s}-{e}.yaml", "argocd_app": f"{s}-{e}",
                                          "health_url": f"http://127.0.0.1:{PORTS[s][e]}/readyz", "auto_promote": e == "dev"} for e in PORTS[s]}}
                    for i, s in ((71, "payments"), (72, "orders"))]  # fmt: skip
        members = [{"team": "shop", "github_id": 901, "login": "soham", "roles": ["developer", "release_manager"]},
                   {"team": "shop", "github_id": 902, "login": "mia", "roles": ["release_manager"]},
                   {"team": "shop", "github_id": 903, "login": "ravi", "roles": ["security_approver"]}]  # fmt: skip
        setup = {
            "members": members,
            "policies": policies,
            "trusted_workflows": [{"workflow_path": WORKFLOW, "commit_sha": TRUSTED}],
            "services": services,
        }
        (self.folder / "setup.yaml").write_text(yaml.safe_dump(setup), encoding="utf-8")
        self.opsee("migrate")
        self.opsee("admin", "bootstrap", "--github-id", "900", "--login", "root")
        self.opsee("admin", "setup", str(self.folder / "setup.yaml"))
        self.start_api()
        self.start_worker()
        self.people = {
            login: Person(self, login, number) for login, number in (("root", 900), ("soham", 901), ("mia", 902), ("ravi", 903))
        }

    def start_api(self) -> None:
        self.start(
            "api", sys.executable, "-m", "opsee.cli", "api", "--port", "9180", "--metrics-port", "9181", **self.environment()
        )
        wait("the API", lambda: urllib.request.urlopen(self.url + "/readyz").status == 200)

    def start_worker(self) -> None:
        self.start("worker", sys.executable, "-m", "opsee.cli", "worker", "--metrics-port", "9182", **self.environment())

    # --- What a test does ---

    def image(self, service: str, **env: str) -> str:
        """A new version of the real demo service, loaded into the cluster. Returns its digest."""
        self.number += 1
        entry = env.pop("ENTRY", None)
        lines = [f"FROM opsee-build:{service}", f"LABEL test.version={self.number}", *(f"ENV {k}={v}" for k, v in env.items())]
        if entry:
            lines.append("ENTRYPOINT " + json.dumps(["sh", "-c", entry]))
        tag = f"opsee-e2e:{service}-{self.number}"
        run("docker", "build", "-q", "-t", tag, "-", stdin="\n".join(lines))
        archive = self.folder / "image.tar"
        run("docker", "save", "-o", str(archive), tag)
        run(*CTR, "images", "import", str(archive))
        full = f"docker.io/library/{tag}"
        digest = next(line.split()[2] for line in run(*CTR, "images", "ls").splitlines() if line.startswith(full + " "))
        run(*CTR, "images", "tag", "--force", full, f"ghcr.io/soham-o/opsee-demo-{service}@{digest}")
        return digest

    def judge(self, digest: str, **counts: int) -> None:
        """Sets what the scanner will find from now on."""
        path = self.folder / "evidence" / f"{digest.removeprefix('sha256:')}.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"attestations": {}}
        found = [
            {"VulnerabilityID": f"TEST-{level}-{i}", "PkgName": "example", "Severity": level.upper()}
            for level, n in counts.items()
            for i in range(n)
        ]
        data["scan"] = {"SchemaVersion": 2, "Results": [{"Class": "os-pkgs", "Vulnerabilities": found}]}
        path.write_text(json.dumps(data), encoding="utf-8")

    def build(
        self,
        service: str,
        author: int = 901,
        *,
        counts: dict[str, int] | None = None,
        certificate: dict[str, str] | None = None,
        **env: str,
    ) -> str:
        """GitHub finishes a trusted build: a run, an image in the registry and signed evidence."""
        digest = self.image(service, **env)
        sha = hashlib.sha1(digest.encode(), usedforsecurity=False).hexdigest()
        repository, number = f"Soham-o/opsee-demo-{service}", 71 if service == "payments" else 72
        now = dt.datetime.now(dt.UTC)
        cert = {"issuer": "https://token.actions.githubusercontent.com", "buildSignerURI": f"https://github.com/{WORKFLOW}@{TRUSTED}", "buildSignerDigest": TRUSTED,
                "sourceRepositoryURI": f"https://github.com/{repository}", "sourceRepositoryIdentifier": str(number), "sourceRepositoryDigest": sha,
                "sourceRepositoryRef": "refs/heads/main", "runnerEnvironment": "github-hosted", **(certificate or {})}  # fmt: skip
        own = f"https://github.com/{WORKFLOW.split('/.github')[0]}/predicate/"
        predicates = {"https://slsa.dev/provenance/v1": {}, "https://cyclonedx.org/bom": {"components": [{"name": "python"}]},
                      own + "test-result/v1": {"result": "PASSED", "tests": 41, "skipped": 0, "source": {"repository": repository, "commit": sha}},
                      own + "scan-result/v1": {"secrets": 0, "config_high": []}}  # fmt: skip
        entries = {k: [{"verificationResult": {"signature": {"certificate": cert}, "statement": {"subject": [{"digest": {"sha256": digest[7:]}}], "predicateType": k, "predicate": v}}}]
                   for k, v in predicates.items()}  # fmt: skip
        (self.folder / "evidence" / f"{digest[7:]}.json").write_text(json.dumps({"attestations": entries}), encoding="utf-8")
        self.judge(digest, **(counts or {}))
        self.state["author"] = author
        self.state["images"][f"soham-o/opsee-demo-{service}:sha-{sha}"] = digest
        self.state["runs"].append({"id": self.number, "run_attempt": 1, "full_name": repository, "repository": {"id": number}, "path": ".github/workflows/ci.yml",
                                   "event": "push", "head_branch": "main", "head_sha": sha, "status": "completed", "conclusion": "success", "actor": {"id": author},
                                   "referenced_workflows": [{"path": f"{WORKFLOW}@{TRUSTED}", "sha": TRUSTED}], "run_started_at": (now - dt.timedelta(minutes=2)).isoformat(),
                                   "updated_at": now.isoformat()})  # fmt: skip
        self.save()
        return digest

    def job(self, name: str) -> None:
        """Runs a periodic job now instead of waiting for its minute."""
        with self.db() as conn:
            conn.execute("INSERT INTO procrastinate_jobs (queue_name, task_name) VALUES ('opsee', %s)", (name,))

    def release(self, digest: str, *status: str, seconds: float = 60) -> dict[str, Any]:
        self.job("reconcile_github")
        text = "SELECT r.*, r.status::text AS status FROM releases r JOIN artifacts a ON a.id = r.artifact_id WHERE a.digest = %s AND r.status::text = ANY(%s)"
        return wait(f"release {status}", lambda: self.sql(text, digest, list(status)), seconds)[0]

    def deployed(self, release: dict[str, Any], environment: str, *status: str, seconds: float = 150) -> dict[str, Any]:
        text = ("SELECT d.*, d.status::text AS status FROM deployments d WHERE release_id = %s AND environment_id = environment_id(%s) AND kind = 'promote'"
                " AND created_at = (SELECT max(created_at) FROM deployments x WHERE x.release_id = d.release_id AND x.environment_id = d.environment_id AND x.kind = 'promote')"
                " AND status::text = ANY(%s)")  # fmt: skip
        return wait(f"{environment} {status}", lambda: self.sql(text, release["id"], environment, list(status)), seconds)[0]

    def promote(self, release: dict[str, Any], environment: str, who: str = "soham") -> None:
        self.people[who].post(f"/releases/{release['id']}/deployments", {"environment": environment})

    def decide(
        self,
        who: str,
        deployment: dict[str, Any],
        decision: str = "approve",
        kind: str = "production_promotion",
        status: tuple[int, ...] = (200,),
    ) -> Any:
        found = next(
            a
            for a in self.people[who].get("/approvals?status=pending")["items"]
            if a["deployment_id"] == str(deployment["id"]) and a["kind"] == kind
        )
        return self.people[who].post(f"/approvals/{found['id']}/decision", {"decision": decision, "reason": "checked in the end-to-end test", "digest": found["digest"],
                                     "policy_evaluation_id": found["policy_evaluation_id"]}, status)  # fmt: skip

    def to_production(self, release: dict[str, Any]) -> dict[str, Any]:
        self.deployed(release, "dev", "succeeded")
        self.promote(release, "staging")
        self.deployed(release, "staging", "succeeded")
        self.promote(release, "prod-sim")
        waiting = self.deployed(release, "prod-sim", "awaiting_approval", seconds=30)
        self.decide("mia", waiting)
        return waiting

    def running(self, service: str, environment: str) -> set[str]:
        """The digests that really run, asked from the cluster and not from OP.see."""
        text = kubectl("get", "pods", "-n", environment, "-l", f"app.kubernetes.io/name={service}", "--field-selector=status.phase=Running", "-o",
                       "jsonpath={range .items[*]}{.spec.containers[0].image}{'\\n'}{end}")  # fmt: skip
        return {line.split("@")[1] for line in text.splitlines() if "@" in line}

    def git(self, *command: str) -> str:
        return run("git", "-C", str(self.folder / "Soham-o/opsee-gitops.git"), *command)
