"""The workflows in a real n8n, set up only from Git. Telegram and OP.see's API are small stand-ins that record requests."""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

ROOT = pathlib.Path(__file__).parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "automation/n8n")]
N8N = os.environ.get("N8N_COMMAND", "/home/claude/rig/n8n/node_modules/.bin/n8n")
KEY = "test-event-key-0123456789"
WHAT = {"service": "orders", "release_number": 42, "environment": "prod-sim"}

from opsee.adapters.runtime import signature  # noqa: E402


class Recorder:
    """Stands in for Telegram (/bot...) and for OP.see (/api/...)."""

    def __init__(self) -> None:
        self.messages: list[str] = []
        self.receipts: list[str] = []
        self.pending: list[dict[str, Any]] = []
        self.broken = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path.startswith("/bot"):
                    if outer.broken:
                        return self.answer(500, {"ok": False})
                    outer.messages.append(body["text"])
                    return self.answer(200, {"ok": True, "result": {"message_id": 1}})
                if self.headers.get("Authorization") != "Bearer test-token":
                    return self.answer(401, {})
                outer.receipts.append(self.path)
                return self.answer(200, {})

            def do_GET(self) -> None:
                self.answer(200, {"items": outer.pending})

            def answer(self, status: int, content: Any) -> None:
                raw = json.dumps(content).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 9401), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


class Rig:
    def __init__(self, folder: pathlib.Path) -> None:
        self.folder, self.out = folder, Recorder()
        self.env = {**os.environ, "N8N_USER_FOLDER": str(folder), "N8N_PORT": "9400", "N8N_LISTEN_ADDRESS": "127.0.0.1", "N8N_DIAGNOSTICS_ENABLED": "false", "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
                    "N8N_TEMPLATES_ENABLED": "false", "N8N_COMMAND": N8N, "OPSEE_URL": "http://127.0.0.1:9401", "OPSEE_PUBLIC_URL": "http://opsee.test", "CHAT_ID": "1", "EVENT_KEY": KEY,
                    "OPSEE_ACCESS": "test-token", "CHANNEL_KEY": "test", "CHANNEL_URL": "http://127.0.0.1:9401", "N8N_RUNNERS_BROKER_PORT": "9402", "N8N_ENFORCE_SETTINGS_FILE_PERMISSIONS": "false"}  # fmt: skip
        self.process: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        with (self.folder / "n8n.log").open("ab") as log:
            self.process = subprocess.Popen([N8N, "start"], env=self.env, stdout=log, stderr=log)
        for _ in range(240):
            time.sleep(0.5)
            try:
                if self.post(b"{}", "x")[0] == 401:  # the workflow answers, not only the server
                    return
            except OSError:
                continue
        raise AssertionError((self.folder / "n8n.log").read_text()[-3000:])

    def stop(self) -> None:
        if self.process:
            self.process.terminate()
            self.process.wait(60)

    @staticmethod
    def post(raw: bytes, given: str, moment: str | None = None) -> tuple[int, str]:
        headers = {
            "Content-Type": "application/json",
            "X-Opsee-Signature": given,
            "X-Opsee-Timestamp": moment or str(int(time.time())),
        }
        try:
            with urllib.request.urlopen(
                urllib.request.Request("http://127.0.0.1:9400/webhook/opsee", raw, headers), timeout=60
            ) as answer:
                return answer.status, answer.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def event(self, kind: str, data: dict[str, Any], identifier: str | None = None) -> tuple[str, int, str]:
        identifier = identifier or str(uuid.uuid4())
        raw = json.dumps(
            {"id": identifier, "type": kind, "version": 1, "correlation_id": str(uuid.uuid4()), "data": data}, separators=(",", ":")
        ).encode()
        moment = str(int(time.time()))
        return (identifier, *self.post(raw, signature(KEY, moment, raw), moment))


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Rig]:
    if not os.path.exists(N8N) and not shutil.which(N8N):
        pytest.skip("needs n8n; set N8N_COMMAND")
    made = Rig(tmp_path_factory.mktemp("n8n"))
    setup = subprocess.run(
        [os.environ.get("NODE_COMMAND", "node"), str(ROOT / "automation/n8n/setup.mjs")], env=made.env, capture_output=True, text=True, check=False
    )
    assert setup.returncode == 0, setup.stdout + setup.stderr
    made.start()
    yield made
    made.stop()
    made.out.server.shutdown()


def test_the_files_in_git_are_the_generated_ones() -> None:
    import make_workflows

    for name, text in make_workflows.files().items():
        assert (ROOT / "automation/n8n/workflows" / name).read_text(encoding="utf-8") == text
        assert KEY not in text


@pytest.mark.parametrize(
    ("kind", "data", "parts"),
    [
        ("approval.requested", {**WHAT, "approval_kind": "production_promotion", "expires_at": "2026-12-31T10:15:00Z", "review_url": "http://opsee.test/approvals/1"},
         ["Decision needed: orders 42 in prod-sim", "production promotion", "cannot approve", "/approvals/1"]),
        ("approval.decided", {**WHAT, "approval_kind": "production_promotion", "decision": "approve", "self_approval": True}, ["Approved", "self-approval"]),
        ("approval.decided", {**WHAT, "approval_kind": "production_promotion", "decision": "reject", "self_approval": False}, ["Rejected"]),
        ("approval.expired", WHAT, ["Expired"]),
        ("release.blocked", {"service": "orders", "release_number": 42, "rules": ["critical_vulnerabilities"]}, ["Blocked", "critical vulnerabilities"]),
        ("pipeline.failed", {"service": "orders", "run_id": 1, "summary": "Job <b>test</b> & lint failed"}, ["Build failed", "&lt;b&gt;test&lt;/b&gt; &amp; lint"]),
        ("deployment.succeeded", {**WHAT, "kind": "promote"}, ["Deployment succeeded"]),
        ("deployment.failed", {**WHAT, "kind": "rollback"}, ["Rollback FAILED"]),
        ("incident.opened", {"service": "orders", "environment": "prod-sim", "kind": "rollback_blocked", "severity": "critical", "reason_code": "critical_vulnerability",
                             "action_required": "recovery_decision", "review_url": "http://opsee.test/incidents/1"}, ["ACT NOW", "critical vulnerability", "release manager"]),
        ("incident.resolved", {"service": "orders", "environment": "prod-sim"}, ["Incident closed"]),
    ],
)  # fmt: skip
def test_every_event_becomes_one_message(rig: Rig, kind: str, data: dict[str, Any], parts: list[str]) -> None:
    before = len(rig.out.messages)
    identifier, status, body = rig.event(kind, data)
    assert status == 200, body
    assert len(rig.out.messages) == before + 1
    for part in parts:
        assert part in rig.out.messages[-1]
    time.sleep(0.5)
    assert rig.out.receipts[-1] == f"/api/v1/notifications/{identifier}/receipt"


def test_forged_changed_and_old_messages_are_refused(rig: Rig) -> None:
    before = len(rig.out.messages)
    raw, now = b'{"id":"1","type":"deployment.succeeded","data":{}}', str(int(time.time()))
    old = str(int(time.time()) - 301)
    good = signature(KEY, now, raw)
    for body, given, moment in ((raw, "", now), (raw, signature("another", now, raw), now), (raw + b" ", good, now), (raw, good, str(int(now) + 1)), (raw, signature(KEY, old, raw), old),
                                (raw, good[:-1], now), (b"not json", signature(KEY, now, b"not json"), now)):  # fmt: skip
        assert rig.post(body, given, moment)[0] in (401, 422)  # n8n itself refuses a body that is not JSON
    assert len(rig.out.messages) == before


def test_a_repeated_event_is_sent_once_even_after_a_restart(rig: Rig) -> None:
    identifier, _, _ = rig.event("deployment.succeeded", {**WHAT, "kind": "promote"})
    before = len(rig.out.messages)
    time.sleep(3)  # n8n saves what it has sent just after its answer. OP.see never repeats an event before ten seconds have passed.
    assert rig.event("deployment.succeeded", WHAT, identifier)[1:] == (200, '{"status":"duplicate"}')
    rig.stop()
    rig.start()
    assert "duplicate" in rig.event("deployment.succeeded", WHAT, identifier)[2]
    assert len(rig.out.messages) == before


def test_a_broken_channel_is_reported_so_that_opsee_tries_again(rig: Rig) -> None:
    rig.out.broken = True
    identifier, status, _ = rig.event("incident.resolved", WHAT)
    assert status == 500
    rig.out.broken = False
    before = len(rig.out.messages)
    assert rig.event("incident.resolved", WHAT, identifier)[1] == 200
    assert len(rig.out.messages) == before + 1


def test_unknown_events_are_accepted_and_ignored(rig: Rig) -> None:
    before = len(rig.out.messages)
    assert rig.event("something.new", {})[1] == 200
    assert len(rig.out.messages) == before


def test_reminders_name_only_old_requests(rig: Rig) -> None:
    now = dt.datetime.now(dt.UTC)
    base = {"service": "orders", "environment": "prod-sim", "kind": "production_promotion", "expires_at": "2026-12-31T10:15:00Z"}
    rig.out.pending = [
        {**base, "release_number": 7, "requested_at": (now - dt.timedelta(hours=3)).isoformat()},
        {**base, "release_number": 8, "requested_at": now.isoformat()},
    ]
    rig.stop()  # the command line needs the port of the task runner
    run = subprocess.run(
        [N8N, "execute", "--id=opseeReminder001"], env=rig.env, capture_output=True, text=True, check=False, timeout=120
    )
    assert run.returncode == 0, run.stdout[-1500:] + run.stderr[-500:]
    assert "1 approval is still waiting" in rig.out.messages[-1]
    assert "orders 7" in rig.out.messages[-1]
    assert "orders 8" not in rig.out.messages[-1]
    rig.start()
