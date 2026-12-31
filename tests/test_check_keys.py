"""tools/check_keys.py against a small stand-in for GitHub."""

from __future__ import annotations

import base64
import json
import pathlib
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import jwt
import pytest

SCRIPT = pathlib.Path(__file__).parents[1] / "tools/check_keys.py"
READ = {"actions": "read", "checks": "read", "contents": "read", "metadata": "read", "pull_requests": "read"}


class GitHub:
    def __init__(self, public: dict[str, bytes]) -> None:
        self.permissions: dict[str, dict[str, str]] = {"1": dict(READ), "2": {"contents": "write", "metadata": "read"}}
        self.repositories = {"1": ["opsee-demo-payments", "opsee-demo-orders"], "2": ["opsee-gitops"]}
        self.methods: list[tuple[str, str]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def do_GET(self) -> None:
                outer.methods.append((self.command, self.path.split("?")[0]))
                bearer = self.headers.get("Authorization", "").removeprefix("Bearer ")
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                if self.path == "/login/oauth/access_token":
                    return self.answer(
                        200, {"error": "bad_verification_code" if "good-client-value" in body else "incorrect_client_credentials"}
                    )
                if self.path.startswith("/app"):
                    claimed = str(jwt.decode(bearer, options={"verify_signature": False})["iss"])
                    try:
                        jwt.decode(bearer, public[claimed], algorithms=["RS256"])
                    except jwt.InvalidTokenError:
                        return self.answer(401, {})
                    if self.path == "/app":
                        return self.answer(200, {"owner": {"login": "o"}})
                    if self.path == "/app/installations":
                        return self.answer(200, [{"id": int(claimed), "permissions": outer.permissions[claimed]}])
                    return self.answer(201, {"token": f"made-{claimed}"})
                if self.path.startswith("/installation/repositories"):
                    return self.answer(
                        200, {"repositories": [{"name": n} for n in outer.repositories[bearer.removeprefix("made-")]]}
                    )
                if self.path == "/installation/token":
                    return self.answer(204, None)
                self.answer(200, {"workflow_runs": [{"conclusion": "success"}]})

            do_POST = do_DELETE = do_GET

            def answer(self, status: int, content: Any) -> None:
                raw = b"" if content is None else json.dumps(content).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def place(tmp_path: pathlib.Path) -> Iterator[tuple[pathlib.Path, GitHub]]:
    (tmp_path / "tools").mkdir()
    (tmp_path / "secrets").mkdir()
    shutil.copy(SCRIPT, tmp_path / "tools")
    public = {}
    for number, name in (("1", "reader_app.pem"), ("2", "deployer_app.pem")):
        file = tmp_path / "secrets" / name
        subprocess.run(["openssl", "genrsa", "-traditional", "-out", str(file), "2048"], check=True, capture_output=True)
        public[number] = subprocess.run(["openssl", "rsa", "-in", str(file), "-pubout"], check=True, capture_output=True).stdout
    (tmp_path / "secrets/oauth_client").write_text("good-client-value", encoding="utf-8")
    (tmp_path / ".env").write_text(
        "OPSEE_OAUTH_CLIENT_ID=c\r\nOPSEE_READER_APP_ID=1\r\nOPSEE_DEPLOYER_APP_ID=2\r\n", encoding="utf-8-sig"
    )
    hub = GitHub(public)
    yield tmp_path, hub
    hub.server.shutdown()


def check(place: tuple[pathlib.Path, GitHub]) -> tuple[int, str]:
    folder, hub = place
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "CHECK_API": hub.address,
        "CHECK_WEB": hub.address,
        "NO_PROXY": "127.0.0.1",
        "no_proxy": "127.0.0.1",
    }
    run = subprocess.run(
        [sys.executable, str(folder / "tools/check_keys.py")], env=env, capture_output=True, text=True, check=False
    )
    text = run.stdout + run.stderr
    for file in (folder / "secrets").iterdir():  # nothing secret is ever shown
        content = file.read_text(encoding="utf-8").strip()
        assert content not in text
        assert not any(len(line) > 20 and line in text for line in content.splitlines() if not line.startswith("-----"))
    assert "made-" not in text
    return run.returncode, text


def test_good_keys_pass_and_nothing_is_changed(place: tuple[pathlib.Path, GitHub]) -> None:
    code, text = check(place)
    assert code == 0, text
    assert "everything is right" in text
    changing = {(m, p) for m, p in place[1].methods if m != "GET"}
    assert changing == {("POST", "/app/installations/1/access_tokens"), ("POST", "/app/installations/2/access_tokens"),
                        ("DELETE", "/installation/token"), ("POST", "/login/oauth/access_token")}  # fmt: skip


@pytest.mark.parametrize("wrong", ["<1>", "Iv23abc", "1 2"])
def test_an_app_id_that_is_not_a_number_is_named_before_github_is_asked(place: tuple[pathlib.Path, GitHub], wrong: str) -> None:
    folder, hub = place
    (folder / ".env").write_text(
        f"OPSEE_OAUTH_CLIENT_ID=c\nOPSEE_READER_APP_ID={wrong}\nOPSEE_DEPLOYER_APP_ID=2\n", encoding="utf-8"
    )
    code, text = check(place)
    assert code == 1
    assert "FAIL opsee-reader: OPSEE_READER_APP_ID in .env must be only digits" in text
    assert "1 things are wrong" in text
    assert ("POST", "/app/installations/1/access_tokens") not in hub.methods


def test_each_mistake_is_named(place: tuple[pathlib.Path, GitHub]) -> None:
    folder, hub = place
    hub.permissions["1"]["contents"] = "write"
    hub.repositories["2"].append("something-else")
    (folder / "secrets/oauth_client").write_text("another-client-value", encoding="utf-8")
    code, text = check(place)
    assert code == 1
    assert "3 things are wrong" in text
    assert "something-else" in text
    a, b = folder / "secrets/reader_app.pem", folder / "secrets/deployer_app.pem"
    first, second = a.read_bytes(), b.read_bytes()
    a.write_bytes(second)
    b.write_bytes(first)
    code, text = check(place)
    assert text.count("do they belong together?") == 2
    a.unlink()
    assert "FAIL opsee-reader: App ID in .env" in check(place)[1]
    assert base64.b64encode(first)[:20].decode() not in text
