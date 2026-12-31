"""GitHub as an App: reading runs (opsee-reader) and writing one repository (opsee-deployer)."""

from __future__ import annotations

import base64
import datetime as dt
import re
import threading
import time
from collections.abc import Sequence
from typing import Any

import jwt

from opsee.adapters.http import Http
from opsee.errors import TemporaryFailure
from opsee.ports import GitOpsFile, Job, Run

DIGEST_LINE = re.compile(r"^(?P<head>[ \t]*digest:[ \t]*)\"?(?P<digest>sha256:[0-9a-f]{64})?\"?[ \t]*$", re.M)
FIRST_LOOK = dt.timedelta(days=7)  # a service that was registered today should not look empty


def _time(value: str | None) -> dt.datetime | None:
    return dt.datetime.fromisoformat(value) if value else None


class GitHubApp:
    """Signs in as an App and keeps one-hour installation tokens in memory only."""

    def __init__(self, http: Http, app_id: str, private_key: str) -> None:
        self._http, self._app_id, self._key = http, app_id, private_key
        self._tokens: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def _headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def token(self, repository: str) -> str:
        with self._lock:
            token, until = self._tokens.get(repository, ("", 0.0))
            if time.time() < until - 300:
                return token
            now = int(time.time())
            signed = jwt.encode({"iat": now - 30, "exp": now + 540, "iss": self._app_id}, self._key, algorithm="RS256")
            found = self._http.json("GET", f"/repos/{repository}/installation", headers=self._headers(signed))
            made = self._http.json("POST", f"/app/installations/{found['id']}/access_tokens", headers=self._headers(signed), ok=(201,),
                                   json={"repositories": [repository.split("/")[1]]})  # fmt: skip
            until = dt.datetime.fromisoformat(made["expires_at"]).timestamp()
            self._tokens[repository] = (made["token"], until)
            return str(made["token"])

    def call(self, method: str, repository: str, path: str, ok: tuple[int, ...] = (200,), **kwargs: Any) -> Any:
        return self._http.json(method, f"/repos/{repository}{path}", headers=self._headers(self.token(repository)), ok=ok, **kwargs)


class GitHubRuns:
    def __init__(self, app: GitHubApp) -> None:
        self._app = app

    def run(self, repository: str, run_id: int) -> Run:
        data = self._app.call("GET", repository, f"/actions/runs/{int(run_id)}")
        jobs = self._app.call("GET", repository, f"/actions/runs/{int(run_id)}/jobs?per_page=100")["jobs"]
        commit = self._app.call("GET", repository, f"/commits/{data['head_sha']}")
        author = (commit.get("author") or {}).get("id") or (data.get("actor") or {}).get("id")
        if not isinstance(author, int):
            raise TemporaryFailure("GitHub did not name an author")
        called = tuple((w["path"].split("@")[0], w["sha"]) for w in data.get("referenced_workflows") or [])
        pulls = data.get("pull_requests") or []
        return Run(
            id=data["id"], attempt=data["run_attempt"], repository_id=data["repository"]["id"], workflow_path=data["path"],
            event=data["event"], head_branch=data["head_branch"], head_sha=data["head_sha"], status=data["status"],
            conclusion=data["conclusion"], author_id=author, called_workflows=called,
            pull_request=pulls[0]["number"] if pulls else None, started_at=_time(data.get("run_started_at")),
            completed_at=_time(data.get("updated_at")) if data["status"] == "completed" else None,
            jobs=tuple(self._job(j) for j in jobs), failed_tests=self._failed_tests(repository, jobs),
        )  # fmt: skip

    @staticmethod
    def _job(job: dict[str, Any]) -> Job:
        failed = next((s["name"] for s in job.get("steps") or [] if s.get("conclusion") not in (None, "success", "skipped")), None)
        return Job(job["id"], job["name"], job["conclusion"], failed, _time(job.get("started_at")), _time(job.get("completed_at")))

    def _failed_tests(self, repository: str, jobs: list[dict[str, Any]]) -> tuple[str, ...]:
        """Names only, from the check annotations. Logs are not downloaded."""
        names: list[str] = []
        for job in jobs:
            if job["conclusion"] == "failure":
                for note in self._app.call("GET", repository, f"/check-runs/{job['id']}/annotations"):
                    names += re.findall(r"FAILED ([\w./\[\]:-]{1,200})", note.get("message") or "")
        return tuple(dict.fromkeys(names))

    def runs_since(self, repository: str, cursor: str | None) -> tuple[Sequence[int], str]:
        """Completed runs since the cursor (the first time: of the last week), with ten minutes of overlap for runs that finished late."""
        start = dt.datetime.now(dt.UTC)
        since = dt.datetime.fromisoformat(cursor) - dt.timedelta(minutes=10) if cursor else start - FIRST_LOOK
        found: list[int] = []
        for page in range(1, 11):
            data = self._app.call("GET", repository, "/actions/runs",
                                  params={"status": "completed", "created": f">={since - dt.timedelta(hours=2):%Y-%m-%dT%H:%M:%SZ}",
                                          "per_page": 100, "page": page})  # fmt: skip
            found += [r["id"] for r in data["workflow_runs"] if dt.datetime.fromisoformat(r["updated_at"]) >= since]
            if len(data["workflow_runs"]) < 100:
                return sorted(found), start.isoformat()
        return sorted(found), cursor or since.isoformat()  # too many pages: do not move the cursor


class Ghcr:
    """Tag to digest for public images. The digest is only a starting point; the attestations bind it."""

    def __init__(self, http: Http) -> None:
        self._http = http

    def digest(self, image: str, tag: str) -> str | None:
        name = image.removeprefix("ghcr.io/")
        token = self._http.json("GET", "/token", params={"service": "ghcr.io", "scope": f"repository:{name}:pull"})["token"]
        accept = "application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"
        answer = self._http.request(
            "HEAD", f"/v2/{name}/manifests/{tag}", headers={"Authorization": f"Bearer {token}", "Accept": accept}, ok=(200, 404)
        )
        if answer.status_code == 404:
            return None
        digest = answer.headers.get("docker-content-digest", "")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise TemporaryFailure("the registry gave no digest")
        return digest


def replace_digest(content: str, digest: str) -> str:
    """Change the one `digest:` line and nothing else. Zero or several lines are an error."""
    if len(DIGEST_LINE.findall(content)) != 1:
        raise TemporaryFailure("the GitOps file does not have exactly one digest line")
    return DIGEST_LINE.sub(lambda m: f'{m["head"]}"{digest}"', content)


class GitHubGitOps:
    def __init__(self, app: GitHubApp, repository: str, branch: str, attempts: int = 4) -> None:
        self._app, self._repository, self._branch, self._attempts = app, repository, branch, attempts

    def _file(self, path: str) -> tuple[str, str]:
        data = self._app.call("GET", self._repository, f"/contents/{path}", params={"ref": self._branch})
        return base64.b64decode(data["content"]).decode(), data["sha"]

    def read(self, path: str) -> GitOpsFile:
        content, blob = self._file(path)
        found = DIGEST_LINE.search(content)
        return GitOpsFile(found["digest"] if found else None, blob)

    def find_commit(self, path: str, deployment_id: str) -> str | None:
        commits = self._app.call("GET", self._repository, "/commits", params={"path": path, "sha": self._branch, "per_page": 50})
        line = f"Opsee-Deployment-Id: {deployment_id}"
        return next((c["sha"] for c in commits if line in c["commit"]["message"].splitlines()), None)

    def write_digest(self, path: str, image: str, digest: str, message: str) -> str:
        """The file's blob SHA makes GitHub refuse a write that is based on an older version."""
        for _ in range(self._attempts):
            content, blob = self._file(path)
            new = replace_digest(content, digest)
            body = {"message": message, "content": base64.b64encode(new.encode()).decode(), "sha": blob, "branch": self._branch}
            answer = self._app.call("PUT", self._repository, f"/contents/{path}", ok=(200, 201, 409), json=body)
            if "commit" in answer:
                return str(answer["commit"]["sha"])
        raise TemporaryFailure("other changes to the GitOps repository kept getting in first")
