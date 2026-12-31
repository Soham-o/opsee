"""The real adapters against recorded shapes of the real answers. No network."""

from __future__ import annotations

import base64
import copy
import datetime as dt
import json
import pathlib
import stat
from collections.abc import Callable
from typing import Any

import httpx2
import jwt
import pytest
from conftest import TRUSTED, WORKFLOW
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from opsee.access import GitHubSignIn
from opsee.adapters.evidence import GhAttestations, Trivy, identity_problems, summarise
from opsee.adapters.github import Ghcr, GitHubApp, GitHubGitOps, GitHubRuns, replace_digest
from opsee.adapters.http import Http
from opsee.adapters.runtime import ArgoCd, HealthProbe, N8n, NoMetrics, NoNotifier, Prometheus, signature
from opsee.errors import Problem, RateLimited, TemporaryFailure

DIGEST = "sha256:" + "d" * 64
SHA = "c" * 40
SERVICE: dict[str, Any] = {
    "repo_full_name": "Soham-o/opsee-demo-orders",
    "github_repo_id": 77,
    "release_branch": "main",
    "trusted_workflow": WORKFLOW,
}
ARTIFACT: dict[str, Any] = {"image_repository": "ghcr.io/soham-o/opsee-demo-orders", "digest": DIGEST, "source_sha": SHA}
Handler = Callable[[httpx2.Request], httpx2.Response]


def http(handler: Handler) -> Http:
    return Http("https://api.test", transport=httpx2.MockTransport(handler))


def always(status: int, body: Any = None, headers: dict[str, str] | None = None) -> Handler:
    return lambda _: httpx2.Response(status, json=body, headers=headers)


@pytest.fixture(scope="session")
def key() -> str:
    made = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return made.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


# --- HTTP ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [301, 302, 400, 401, 403, 404, 500, 503])
def test_every_unexpected_answer_is_a_temporary_failure(status: int) -> None:
    with pytest.raises(TemporaryFailure):
        http(always(status, {}, {"location": "https://evil.test"})).json("GET", "/x")


@pytest.mark.parametrize(
    ("status", "headers", "wait"),
    [(429, {"retry-after": "7"}, 7), (403, {"x-ratelimit-remaining": "0"}, 60), (403, {"retry-after": "9"}, 9)],
)
def test_rate_limits_say_how_long_to_wait(status: int, headers: dict[str, str], wait: int) -> None:
    with pytest.raises(RateLimited) as found:
        http(always(status, {}, headers)).json("GET", "/x")
    assert found.value.retry_after == wait


def test_large_and_broken_answers_are_refused() -> None:
    def broken(_: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no route")

    for handler in (
        lambda _: httpx2.Response(200, content=b"x" * (11 * 1024 * 1024)),
        lambda _: httpx2.Response(200, content=b"<html>"),
        broken,
    ):
        with pytest.raises(TemporaryFailure):
            http(handler).json("GET", "/x")


# --- GitHub ---------------------------------------------------------------------------------------------


class FakeGitHub:
    """Enough of the REST API to run the App sign-in, one run and one GitOps file."""

    def __init__(self) -> None:
        self.tokens = 0
        self.conflicts = 0
        self.calls: list[str] = []
        self.content = 'service: orders\nimage:\n  repository: ghcr.io/x/y\n  digest: ""\n'
        self.commits: list[dict[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        self.calls.append(f"{request.method} {path}")
        if path.endswith("/installation"):
            claims = jwt.decode(request.headers["authorization"].removeprefix("Bearer "), options={"verify_signature": False})
            assert claims["iss"] == "123"
            assert claims["exp"] - claims["iat"] <= 600
            return httpx2.Response(200, json={"id": 5})
        if path == "/app/installations/5/access_tokens":
            self.tokens += 1
            assert len(json.loads(request.content)["repositories"]) == 1
            return httpx2.Response(
                201,
                json={"token": "installation-value", "expires_at": (dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)).isoformat()},
            )
        assert request.headers["authorization"] == "Bearer installation-value"
        return self.repository(request, path)

    def repository(self, request: httpx2.Request, path: str) -> httpx2.Response:
        if path.endswith("/actions/runs/9"):
            return httpx2.Response(200, json={"id": 9, "run_attempt": 2, "repository": {"id": 77}, "path": ".github/workflows/ci.yml", "event": "push",
                                   "head_branch": "main", "head_sha": SHA, "status": "completed", "conclusion": "failure", "actor": {"id": 1},
                                   "referenced_workflows": [{"path": WORKFLOW + "@" + TRUSTED, "sha": TRUSTED}], "pull_requests": [{"number": 3}],
                                   "run_started_at": "2026-12-30T10:00:00Z", "updated_at": "2026-12-30T10:05:00Z"})  # fmt: skip
        if path.endswith("/actions/runs/9/jobs"):
            steps = [{"name": "Checkout", "conclusion": "success"}, {"name": "Run tests", "conclusion": "failure"}]
            return httpx2.Response(
                200,
                json={
                    "jobs": [
                        {"id": 1, "name": "test", "conclusion": "failure", "steps": steps},
                        {"id": 2, "name": "x", "conclusion": "skipped"},
                    ]
                },
            )
        if path.endswith("/annotations"):
            return httpx2.Response(200, json=[{"message": "FAILED tests/test_x.py::test_total - assert 1 == 2"}, {"message": None}])
        if path.endswith(f"/commits/{SHA}"):
            return httpx2.Response(200, json={"author": {"id": 500}})
        if path.endswith("/actions/runs"):
            page = int(request.url.params["page"])
            now = dt.datetime.now(dt.UTC).isoformat()
            return httpx2.Response(
                200, json={"workflow_runs": [{"id": i, "updated_at": now} for i in range(100 if page == 1 else 3)]}
            )
        if path.endswith("/commits"):
            return httpx2.Response(200, json=self.commits)
        if request.method == "GET":
            return httpx2.Response(
                200, json={"content": base64.b64encode(self.content.encode()).decode(), "sha": f"blob{len(self.commits)}"}
            )
        body = json.loads(request.content)
        if self.conflicts:
            self.conflicts -= 1
            return httpx2.Response(409, json={"message": "does not match"})
        assert body["sha"] == f"blob{len(self.commits)}"
        self.content = base64.b64decode(body["content"]).decode()
        self.commits.append({"sha": "e" * 40, "commit": {"message": body["message"]}})
        return httpx2.Response(200, json={"commit": {"sha": "e" * 40}})


def test_a_run_is_read_from_the_api(key: str) -> None:
    fake = FakeGitHub()
    runs = GitHubRuns(GitHubApp(http(fake), "123", key))
    run = runs.run("Soham-o/opsee-demo-orders", 9)
    assert (run.author_id, run.attempt, run.pull_request) == (500, 2, 3)
    assert run.called_workflows == ((WORKFLOW, TRUSTED),)
    assert run.jobs[0].failed_step == "Run tests"
    assert run.failed_tests == ("tests/test_x.py::test_total",)
    assert fake.tokens == 1
    found, cursor = runs.runs_since("Soham-o/opsee-demo-orders", "2026-12-30T10:00:00+00:00")
    assert len(found) == 103
    assert cursor > "2026-12-30T10:00:00+00:00"


def test_the_first_look_goes_back_a_week(key: str) -> None:
    now = dt.datetime.now(dt.UTC)
    ages = {1: 0.1, 2: 6.5, 3: 8}
    made = [{"id": i, "updated_at": (now - dt.timedelta(days=days)).isoformat()} for i, days in ages.items()]

    def answer(request: httpx2.Request) -> httpx2.Response:
        return (
            fake(request)
            if request.url.path != "/repos/o/quiet/actions/runs"
            else httpx2.Response(200, json={"workflow_runs": made})
        )

    fake = FakeGitHub()
    runs = GitHubRuns(GitHubApp(http(answer), "123", key))
    assert runs.runs_since("o/quiet", None)[0] == [1, 2]
    assert runs.runs_since("o/quiet", now.isoformat())[0] == []


def test_the_gitops_commit_changes_one_line_and_survives_competition(key: str) -> None:
    fake = FakeGitHub()
    gitops = GitHubGitOps(GitHubApp(http(fake), "123", key), "Soham-o/opsee-gitops", "main")
    assert gitops.read("a.yaml").digest is None
    assert gitops.find_commit("a.yaml", "d-1") is None
    fake.conflicts = 2
    gitops.write_digest("a.yaml", "ghcr.io/x/y", DIGEST, "Deploy\n\nOpsee-Deployment-Id: d-1\n")
    assert fake.content == f'service: orders\nimage:\n  repository: ghcr.io/x/y\n  digest: "{DIGEST}"\n'
    assert gitops.read("a.yaml").digest == DIGEST
    assert gitops.find_commit("a.yaml", "d-1") == "e" * 40
    fake.conflicts = 9
    with pytest.raises(TemporaryFailure):
        gitops.write_digest("a.yaml", "ghcr.io/x/y", DIGEST, "again")


@pytest.mark.parametrize("content", ["image: x\n", 'digest: ""\nother:\n  digest: ""\n', "digest: latest\n"])
def test_a_strange_gitops_file_is_not_touched(content: str) -> None:
    with pytest.raises(TemporaryFailure):
        replace_digest(content, DIGEST)


def test_the_registry_answers_with_a_digest() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/token":
            return httpx2.Response(200, json={"token": "anonymous"})
        if request.url.path.endswith("missing"):
            return httpx2.Response(404)
        return httpx2.Response(200, headers={"docker-content-digest": DIGEST if request.url.path.endswith("good") else "?"})

    registry = Ghcr(http(handler))
    assert registry.digest("ghcr.io/a/b", "good") == DIGEST
    assert registry.digest("ghcr.io/a/b", "missing") is None
    with pytest.raises(TemporaryFailure):
        registry.digest("ghcr.io/a/b", "strange")


def test_sign_in_uses_the_token_once() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/login/oauth/access_token":
            return httpx2.Response(
                200, json={"access_token": "abc"} if b"code=good" in request.content else {"error": "bad_verification_code"}
            )
        return httpx2.Response(200, json={"id": 500, "login": "soham"})

    sign_in = GitHubSignIn(http(handler), http(handler), "client", "value")
    assert sign_in.identity("good", "v", "http://x/cb") == (500, "soham")
    with pytest.raises(Problem):
        sign_in.identity("bad", "v", "http://x/cb")
    assert "code_challenge_method=S256" in sign_in.address("s", "c", "http://x/cb")


# --- Evidence ---------------------------------------------------------------------------------------------


def entry(kind: str = "https://slsa.dev/provenance/v1", predicate: Any = None, **certificate: Any) -> dict[str, Any]:
    cert = {"issuer": "https://token.actions.githubusercontent.com", "buildSignerURI": f"https://github.com/{WORKFLOW}@{TRUSTED}", "buildSignerDigest": TRUSTED,
            "sourceRepositoryURI": "https://github.com/Soham-o/opsee-demo-orders", "sourceRepositoryIdentifier": "77", "sourceRepositoryDigest": SHA,
            "sourceRepositoryRef": "refs/heads/main", "runnerEnvironment": "github-hosted", **certificate}  # fmt: skip
    return {
        "verificationResult": {
            "signature": {"certificate": cert},
            "statement": {"subject": [{"digest": {"sha256": "d" * 64}}], "predicateType": kind, "predicate": predicate},
        }
    }


FORGED = {
    "(a) signed by the application's own workflow": (
        {"buildSignerURI": "https://github.com/Soham-o/opsee-demo-orders/.github/workflows/ci.yml@refs/heads/main"},
        "wrong signer workflow",
    ),
    "(b) called from an unregistered repository": (
        {"sourceRepositoryURI": "https://github.com/evil/copy", "sourceRepositoryIdentifier": "666"},
        "unregistered source repository",
    ),
    "(b2) a new repository with the old name": ({"sourceRepositoryIdentifier": "666"}, "unregistered source repository"),
    "(c) an unreviewed commit of the workflow": ({"buildSignerDigest": "b" * 40}, "unreviewed workflow commit"),
    "another branch": ({"sourceRepositoryRef": "refs/heads/feature"}, "wrong branch"),
    "another commit": ({"sourceRepositoryDigest": "9" * 40}, "wrong source commit"),
    "a self-hosted runner": ({"runnerEnvironment": "self-hosted"}, "not a GitHub-hosted runner"),
    "another issuer": ({"issuer": "https://evil.test"}, "wrong issuer"),
}


@pytest.mark.parametrize("name", FORGED)
def test_forged_evidence_is_named(name: str) -> None:
    """AC-8 (a) to (c) and more. The signature itself is checked by gh before this."""
    change, reason = FORGED[name]
    assert identity_problems(entry(**change), SERVICE, ARTIFACT, [TRUSTED], "https://slsa.dev/provenance/v1") == [reason]


def test_evidence_for_another_digest_or_kind_is_refused() -> None:
    """AC-8 (d)."""
    assert identity_problems(entry(), SERVICE, ARTIFACT, [TRUSTED], "https://slsa.dev/provenance/v1") == []
    other = copy.deepcopy(entry())
    other["verificationResult"]["statement"]["subject"][0]["digest"]["sha256"] = "0" * 64
    assert identity_problems(other, SERVICE, ARTIFACT, [TRUSTED], "https://slsa.dev/provenance/v1") == ["wrong image digest"]
    both = copy.deepcopy(entry())
    both["verificationResult"]["statement"]["subject"].append({"digest": {"sha256": "0" * 64}})
    assert identity_problems(both, SERVICE, ARTIFACT, [TRUSTED], "https://slsa.dev/provenance/v1") == ["wrong image digest"]
    assert identity_problems(entry(), SERVICE, ARTIFACT, [TRUSTED], "other") == ["wrong kind of statement"]
    assert identity_problems({}, SERVICE, ARTIFACT, [TRUSTED], "x") == ["unreadable attestation"]


def script(folder: pathlib.Path, name: str, body: str) -> str:
    path = folder / name
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def base() -> str:
    return "https://github.com/Soham-o/opsee-workflows/predicate/"


def test_gh_results_become_proofs(tmp_path: pathlib.Path) -> None:
    good = {
        "https://slsa.dev/provenance/v1": {}, "https://cyclonedx.org/bom": {"components": [{}, {}]},
        base() + "test-result/v1": {"result": "PASSED", "tests": 20, "skipped": 0, "source": {"repository": "Soham-o/opsee-demo-orders", "commit": SHA}},
        base() + "scan-result/v1": {"secrets": 0, "config_high": ["DS-1"]},
    }  # fmt: skip
    for number, (kind, predicate) in enumerate(good.items()):
        (tmp_path / f"{number}.json").write_text(
            json.dumps([entry(kind, predicate, runnerEnvironment="self-hosted"), entry(kind, predicate)]), encoding="utf-8"
        )
    cases = "\n".join(f'*"{kind}"*) cat {tmp_path}/{number}.json;;' for number, kind in enumerate(good))
    # Like the real gh: without the signer's name, evidence from a reusable workflow is refused.
    named = (
        f'case "$*" in *"--signer-workflow {SERVICE["trusted_workflow"]} "*) ;; *) echo "verifying with issuer" >&2; exit 1;; esac'
    )
    command = script(tmp_path, "gh", f'{named}\ncase "$*" in\n{cases}\nesac')
    proofs = {p.kind: p for p in GhAttestations(command=command).verify(SERVICE, ARTIFACT, [TRUSTED])}
    assert {k: p.status for k, p in proofs.items()} == dict.fromkeys(
        ("provenance", "sbom", "test_report", "secret_scan", "config_scan"), "verified"
    )
    assert proofs["provenance"].summary["signer_commit"] == TRUSTED
    assert proofs["config_scan"].summary["high"] == 1
    revoked = GhAttestations(command=command).verify(SERVICE, ARTIFACT, [])
    assert {p.status for p in revoked} == {"invalid"}


@pytest.mark.parametrize(
    ("kind", "predicate"),
    [("test-result/v1", {"result": "PASSED", "tests": 1, "skipped": 0, "source": {"repository": "Soham-o/opsee-demo-orders", "commit": "0" * 40}}),
     ("test-result/v1", {"result": "FAILED"}), ("test-result/v1", None), ("scan-result/v1", {"secrets": -1, "config_high": []}), ("scan-result/v1", {"secrets": True, "config_high": []})],
)  # fmt: skip
def test_a_signed_but_wrong_statement_is_invalid(tmp_path: pathlib.Path, kind: str, predicate: Any) -> None:
    (tmp_path / "a.json").write_text(json.dumps([entry(base() + kind, predicate)]), encoding="utf-8")
    command = script(
        tmp_path, "gh", f'case "$*" in *{kind}*) cat {tmp_path}/a.json;; *) echo "no attestations found" >&2; exit 1;; esac'
    )
    assert {p.status for p in GhAttestations(command=command).verify(SERVICE, ARTIFACT, [TRUSTED])} == {"invalid"}


def test_missing_attestations_are_not_an_outage_but_errors_are(tmp_path: pathlib.Path) -> None:
    assert (
        GhAttestations(lambda _: "x", script(tmp_path, "gh", 'echo "HTTP 404: Not Found" >&2; exit 1')).verify(
            SERVICE, ARTIFACT, [TRUSTED]
        )
        == []
    )
    for body in ('echo "connection refused" >&2; exit 1', "echo '[]'"):
        with pytest.raises(TemporaryFailure):
            GhAttestations(command=script(tmp_path, "gh", body)).verify(SERVICE, ARTIFACT, [TRUSTED])
    with pytest.raises(TemporaryFailure):
        GhAttestations(command=str(tmp_path / "missing")).verify(SERVICE, ARTIFACT, [TRUSTED])


def report(*found: tuple[str, str, str]) -> dict[str, Any]:
    items = [{"VulnerabilityID": i, "PkgName": p, "Severity": s, "FixedVersion": "2"} for i, p, s in found]
    return {
        "SchemaVersion": 2,
        "ArtifactName": f"ghcr.io/a/b@{DIGEST}",
        "Results": [{"Class": "os-pkgs", "Vulnerabilities": items}],
    }


def test_the_scan_is_counted_once_per_finding(tmp_path: pathlib.Path) -> None:
    data = report(("CVE-1", "a", "HIGH"), ("CVE-1", "a", "HIGH"), ("CVE-2", "b", "UNKNOWN"), ("CVE-3", "c", "LOW"))
    (tmp_path / "r.json").write_text(json.dumps(data), encoding="utf-8")
    body = f'''if [ "$1" = "--version" ]; then echo '{{"Version":"0.77.0","VulnerabilityDB":{{"UpdatedAt":"2026-12-30"}}}}'; exit 0; fi
while [ "$1" != "--output" ]; do shift; done; cp {tmp_path}/r.json "$2"'''
    trivy = Trivy(script(tmp_path, "trivy", body), str(tmp_path))
    proof = trivy.scan("ghcr.io/a/b", DIGEST)
    assert proof.summary == {
        "critical": 0,
        "high": 1,
        "medium": 0,
        "low": 1,
        "unknown": 1,
        "fixable_high": 1,
        "needs_attention": ["HIGH CVE-1 a", "UNKNOWN CVE-2 b"],
    }
    assert (proof.tool_version, proof.data_version) == ("0.77.0", "2026-12-30")
    with pytest.raises(TemporaryFailure):
        trivy.scan("ghcr.io/other/image", DIGEST)
    with pytest.raises(TemporaryFailure):
        Trivy(script(tmp_path, "trivy", "exit 1"), str(tmp_path)).scan("ghcr.io/a/b", DIGEST)


@pytest.mark.parametrize("data", [{}, {"SchemaVersion": 2, "Results": []}, report(("CVE-1", "a", "NEGLIGIBLE"))])
def test_a_scan_that_saw_nothing_is_not_a_clean_scan(data: dict[str, Any]) -> None:
    with pytest.raises(TemporaryFailure):
        summarise(data)


# --- Runtime -----------------------------------------------------------------------------------------------


def test_argocd_state() -> None:
    data = {
        "status": {"sync": {"status": "Synced", "revision": "r"}, "health": {"status": "Healthy"}, "summary": {"images": ["a@b"]}}
    }
    state = ArgoCd(http(always(200, data)), "t").state("orders-dev")
    assert (state.synced, state.health, state.images) == (True, "Healthy", ("a@b",))
    assert ArgoCd(http(always(200, {})), "t").state("orders-dev").health == "Unknown"


def test_health_addresses_are_limited() -> None:
    probe = HealthProbe(transport=httpx2.MockTransport(always(200)))
    for bad in (
        "http://169.254.169.254/latest",
        "http://127.0.0.1/",
        "http://[fc00::1]/",
        "file:///etc/passwd",
        "http://user@1.1.1.1/",
        "http://no-such-host.invalid/",
    ):
        assert probe.check(bad).passed is False
    assert probe.check("http://1.1.1.1/").passed is True
    assert HealthProbe(True, httpx2.MockTransport(always(302, None, {"location": "/"}))).check("http://127.0.0.1/").passed is False
    assert HealthProbe(True, httpx2.MockTransport(always(200))).check("http://169.254.169.254/").passed is False

    assert HealthProbe(True, httpx2.MockTransport(always(200)), ["1.0.0.1"]).check("http://1.1.1.1/").passed is False

    def broken(_: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused")

    assert HealthProbe(True, httpx2.MockTransport(broken)).check("http://127.0.0.1/").observed == {"error": "ConnectError"}


@pytest.mark.parametrize(
    ("requests", "errors", "p95", "passed"),
    [
        ("100", "0", "0.2", True),
        ("100", "3", "0.2", False),
        ("100", "0", "3", False),
        ("100", "0", "NaN", False),
        ("5", "0", "0.1", None),
        (None, "0", "0.1", None),
    ],
)
def test_metrics_judge_only_with_enough_traffic(requests: str | None, errors: str, p95: str, passed: bool | None) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        query = request.url.params["query"]
        assert 'digest="dddddddddddd"' in query
        assert "/readyz" in query
        value = p95 if "quantile" in query else errors if "5.." in query else requests
        return httpx2.Response(200, json={"status": "success", "data": {"result": [{"value": [0, value]}] if value else []}})

    check = Prometheus(http(handler))
    since = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=2)
    if passed is None:
        with pytest.raises(TemporaryFailure):
            check.check("orders", "dev", DIGEST, since)
    else:
        assert check.check("orders", "dev", DIGEST, since)[0].passed is passed
    with pytest.raises(TemporaryFailure):
        Prometheus(http(always(200, {"status": "error"}))).check("orders", "dev", DIGEST, since)
    assert NoMetrics().check("orders", "dev", DIGEST, since) == []


def test_messages_to_n8n_are_signed() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200)

    N8n(http(handler), "/webhook/opsee", "value").send("id-1", b"{}")
    assert seen[0].headers["x-opsee-signature"] == signature("value", seen[0].headers["x-opsee-timestamp"], b"{}")
    with pytest.raises(TemporaryFailure):
        NoNotifier().send("id", b"")
