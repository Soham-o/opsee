"""A stand-in for GitHub and GHCR, for tests on one computer.

The GitOps repository behind it is a real Git repository, served over real Git HTTP, so Argo CD and OP.see
meet real commits and real conflicts. Runs, commits and image tags come from `state.json`.
It checks no signature and must never be used for anything else.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

FOLDER = pathlib.Path(sys.argv[2])
REPOSITORY = FOLDER / "Soham-o/opsee-gitops.git"
LOCK = threading.Lock()
BOT = {
    f"GIT_{who}_{what}": value
    for who in ("AUTHOR", "COMMITTER")
    for what, value in (("NAME", "opsee-deployer[bot]"), ("EMAIL", "none"))
}


def git(*command: str, stdin: bytes | None = None, **env: str) -> str:
    run = subprocess.run(
        ["git", "-C", str(REPOSITORY), *command], input=stdin, capture_output=True, check=True, env={**os.environ, **BOT, **env}
    )
    return run.stdout.decode().strip()


def state() -> dict[str, Any]:
    return json.loads((FOLDER / "state.json").read_text(encoding="utf-8"))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_: Any) -> None:
        pass

    def answer(self, status: int, body: Any = None, headers: dict[str, str] | None = None) -> None:
        raw = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        for name, value in {"Content-Type": "application/json", "Content-Length": str(len(raw)), **(headers or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def handle_any(self) -> None:
        parts = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if (FOLDER / "down").exists():
            self.answer(503, {"message": "down for a test"})
        elif ".git/" in parts.path:
            self.serve_git(parts.path, parts.query, body)
        else:
            self.api(parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}, body)

    do_GET = do_POST = do_PUT = do_HEAD = handle_any

    def serve_git(self, path: str, query: str, body: bytes) -> None:
        env = {**os.environ, "GIT_PROJECT_ROOT": str(FOLDER), "GIT_HTTP_EXPORT_ALL": "1", "PATH_INFO": path, "QUERY_STRING": query, "REQUEST_METHOD": self.command,
               "CONTENT_TYPE": self.headers.get("Content-Type", ""), "CONTENT_LENGTH": str(len(body)), "HTTP_CONTENT_ENCODING": self.headers.get("Content-Encoding", ""),
               "GIT_PROTOCOL": self.headers.get("Git-Protocol", "")}  # fmt: skip
        raw = subprocess.run(["git", "http-backend"], input=body, capture_output=True, check=True, env=env).stdout
        head, _, content = raw.partition(b"\r\n\r\n")
        fields = dict(line.split(": ", 1) for line in head.decode().split("\r\n"))
        self.send_response(int(fields.pop("Status", "200").split()[0]))
        for name, value in fields.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def api(self, path: str, query: dict[str, str], body: bytes) -> None:
        now = dt.datetime.now(dt.UTC)
        if path == "/token":
            return self.answer(200, {"token": "anonymous"})
        if path.endswith("/installation"):
            return self.answer(200, {"id": 1})
        if path.endswith("/access_tokens"):
            return self.answer(201, {"token": "test", "expires_at": (now + dt.timedelta(hours=1)).isoformat()})
        if found := re.fullmatch(r"/v2/(.+)/manifests/(.+)", path):
            digest = state()["images"].get(f"{found[1]}:{found[2]}")
            return self.answer(200 if digest else 404, None, {"Docker-Content-Digest": digest} if digest else None)
        if found := re.fullmatch(r"/repos/Soham-o/opsee-gitops/contents/(.+)", path):
            return self.contents(found[1], body)
        if path == "/repos/Soham-o/opsee-gitops/commits":
            shas = git("log", "-50", "--format=%H", "main", "--", query["path"]).split()
            return self.answer(200, [{"sha": s, "commit": {"message": git("log", "-1", "--format=%B", s)}} for s in shas])
        if found := re.fullmatch(r"/repos/(.+?)/actions/runs(?:/(\d+))?(/jobs)?", path):
            runs = [r for r in state()["runs"] if r["full_name"] == found[1]]
            if not found[2]:
                return self.answer(200, {"workflow_runs": runs if query.get("page") == "1" else []})
            run = next((r for r in runs if str(r["id"]) == found[2]), None)
            if run is None:
                return self.answer(404, {})
            return self.answer(
                200,
                {"jobs": [{"id": run["id"] * 10, "name": "build", "conclusion": run["conclusion"], "steps": []}]}
                if found[3]
                else run,
            )
        if found := re.fullmatch(r"/repos/(.+?)/commits/([0-9a-f]{40})", path):
            return self.answer(200, {"author": {"id": state()["author"]}})
        return self.answer(404, {"message": path})

    def contents(self, path: str, body: bytes) -> None:
        with LOCK:
            blob = git("rev-parse", f"main:{path}")
            if self.command == "GET":
                content = subprocess.run(
                    ["git", "-C", str(REPOSITORY), "cat-file", "blob", blob], capture_output=True, check=True
                ).stdout
                return self.answer(200, {"sha": blob, "content": base64.b64encode(content).decode()})
            wanted = json.loads(body)
            if wanted["sha"] != blob:
                return self.answer(409, {"message": f"{path} does not match {wanted['sha']}"})
            index = str(FOLDER / "index")
            pathlib.Path(index).unlink(missing_ok=True)
            parent = git("rev-parse", "main")
            git("read-tree", parent, GIT_INDEX_FILE=index)
            new = git("hash-object", "-w", "--stdin", stdin=base64.b64decode(wanted["content"]))
            git("update-index", "--cacheinfo", f"100644,{new},{path}", GIT_INDEX_FILE=index)
            commit = git("commit-tree", git("write-tree", GIT_INDEX_FILE=index), "-p", parent, "-m", wanted["message"])
            git("update-ref", "refs/heads/main", commit, parent)
        if (FOLDER / "slow-answer").exists():  # the commit exists, but the caller does not know yet
            time.sleep(float((FOLDER / "slow-answer").read_text(encoding="utf-8")))
        return self.answer(200, {"commit": {"sha": commit}})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
