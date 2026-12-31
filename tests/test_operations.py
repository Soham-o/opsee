"""Configuration, command line, logs and the parts put together for real."""

from __future__ import annotations

import json
import logging
import os
import pathlib
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import psycopg
import pytest
import yaml
from conftest import STANDARD, WORKFLOW, Rig
from pydantic import ValidationError

from opsee import assembly, cli, telemetry
from opsee.config import load
from opsee.db import migrate

SETUP = {
    "members": [{"team": "shop", "github_id": 500, "login": "soham", "roles": ["release_manager", "developer"]}],
    "policies": [STANDARD],
    "trusted_workflows": [{"workflow_path": WORKFLOW, "commit_sha": "a" * 40}],
    "services": [{"slug": "orders", "team": "shop", "github_repo_id": 77, "repo_full_name": "a/orders", "image_repository": "ghcr.io/a/orders", "runtime": "python",
                  "trusted_workflow": WORKFLOW, "environments": {"dev": {"policy": "standard@1", "gitops_path": "apps/orders-dev.yaml", "argocd_app": "orders-dev",
                                                                         "health_url": "http://orders.test/"}}}],
}  # fmt: skip


def test_settings_come_from_values_or_files(tmp_path: pathlib.Path) -> None:
    (tmp_path / "s").write_text("from-a-file\n", encoding="utf-8")
    settings = load({"OPSEE_DEMO_MODE": "true", "OPSEE_ARGOCD_TOKEN_FILE": str(tmp_path / "s"), "PATH": "x"})
    assert settings.demo_mode is True
    assert settings.argocd_token.get_secret_value() == "from-a-file"
    assert "from-a-file" not in repr(settings)
    with pytest.raises(ValidationError):
        load({"OPSEE_DEMO_MOD": "true"})
    with pytest.raises(ValueError, match="twice"):
        load({"OPSEE_ARGOCD_TOKEN": "a", "OPSEE_ARGOCD_TOKEN_FILE": str(tmp_path / "s")})


def test_logs_hide_secrets_and_carry_the_correlation() -> None:
    record = logging.LogRecord("x", logging.INFO, "f", 1, "Authorization: Bearer abc.def and ghp_%s", ("a" * 36,), None)
    with telemetry.follow("test", "corr-1"):
        line = json.loads(telemetry.JsonFormatter().format(record))
    assert "abc.def" not in line["message"]
    assert "ghp_" not in line["message"]
    assert line["correlation_id"] == "corr-1"


def test_the_command_line_sets_up_a_server(
    rig: Rig, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPSEE_DATABASE_URL", rig.dsn)
    file = tmp_path / "setup.yaml"
    file.write_text(yaml.safe_dump(SETUP), encoding="utf-8")
    cli.main(["migrate"])
    with pytest.raises(SystemExit):
        cli.main(["admin", "setup", str(file)])
    cli.main(["admin", "bootstrap", "--github-id", "500", "--login", "soham"])
    with pytest.raises(SystemExit):
        cli.main(["admin", "bootstrap", "--github-id", "501", "--login", "other"])
    for _ in range(2):
        cli.main(["admin", "setup", str(file)])
    assert rig.sql("SELECT count(*) AS n FROM services")[0]["n"] == 1
    assert rig.sql("SELECT max(version) AS n FROM policy_versions")[0]["n"] == 1
    cli.main(["verify-audit"])
    assert '"intact": true' in capsys.readouterr().out
    with rig.owner() as conn:
        conn.execute("ALTER TABLE audit_events DISABLE TRIGGER USER")
        conn.execute("DELETE FROM audit_events WHERE seq = 2")
    with pytest.raises(SystemExit):
        cli.main(["verify-audit"])


def test_the_token_for_n8n_can_report_but_not_decide(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPSEE_DATABASE_URL", rig.dsn)
    with pytest.raises(SystemExit):
        cli.main(["admin", "machine-token"])
    cli.main(["admin", "bootstrap", "--github-id", "500", "--login", "soham"])
    capsys.readouterr()
    cli.main(["admin", "machine-token"])
    first = capsys.readouterr().out
    assert first.startswith("opsee_")
    assert first.count("\n") == 1  # the output goes straight into a file
    cli.main(["admin", "machine-token", "--days", "7"])
    second = capsys.readouterr().out
    rows = rig.sql("SELECT scopes, revoked_at, token_sha256 FROM api_tokens ORDER BY name")
    assert [r["revoked_at"] is None for r in rows] == [False, True]
    assert rows[1]["scopes"] == ["approvals:read", "notifications:receipt"]
    assert second.strip() not in str(rows)
    assert [r["action"] for r in rig.sql("SELECT action FROM audit_events WHERE starts_with(action, 'token.') ORDER BY seq")] == [
        "token.issued",
        "token.revoked",
        "token.issued",
    ]


def test_a_changed_migration_is_refused(rig: Rig) -> None:
    with rig.owner() as conn:
        conn.execute("UPDATE schema_migrations SET sha256 = 'x' WHERE name LIKE '0001%'")
    with pytest.raises(RuntimeError, match="was changed"):
        migrate(rig.dsn)


def test_the_real_parts_fit_together() -> None:
    ctx = assembly.build(load({"OPSEE_DATABASE_URL": "dbname=postgres", "OPSEE_DATABASE_ROLE": "postgres", "OPSEE_N8N_URL": "http://n8n.test",
                               "OPSEE_PROMETHEUS_URL": "http://p.test"}))  # fmt: skip
    with ctx.tx() as conn:
        conn.execute("SELECT 1")
    ctx.pool.close()


def free_port() -> int:
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return int(found.getsockname()[1])


def test_api_and_worker_as_real_processes(template: str, tmp_path: pathlib.Path) -> None:
    """Starts both commands, lets the worker do one job, and stops both cleanly."""
    name = f"opsee_process_{os.getpid()}"
    (tmp_path / "role").write_text("for-this-test", encoding="utf-8")
    with psycopg.connect("dbname=postgres", autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
    port, api_metrics, worker_metrics = free_port(), free_port(), free_port()
    source = str(pathlib.Path(__file__).parents[1] / "src")
    env = {**os.environ, "OPSEE_DATABASE_URL": f"dbname={name}", "PYTHONPATH": source}
    subprocess.run(
        [sys.executable, "-m", "opsee.cli", "migrate"],
        env={**env, "OPSEE_SERVICE_PASSWORD_FILE": str(tmp_path / "role")},
        check=True,
    )
    env["OPSEE_DATABASE_URL"] = f"dbname={name} user=opsee_app password=for-this-test"  # what Compose does
    command = [sys.executable, "-m", "opsee.cli"]
    processes = [
        subprocess.Popen(
            [*command, "api", "--port", str(port), "--metrics-port", str(api_metrics)], env=env, stdout=subprocess.PIPE
        ),
        subprocess.Popen([*command, "worker", "--metrics-port", str(worker_metrics)], env=env, stdout=subprocess.PIPE),
    ]
    try:
        with psycopg.connect(f"dbname={name}", autocommit=True) as conn:
            message = conn.execute(
                "INSERT INTO notifications (event_type, dedupe_key, payload) VALUES ('x','x','{\"correlation_id\": null}') RETURNING id::text"
            ).fetchone()
            assert message
            conn.execute("INSERT INTO procrastinate_jobs (queue_name, task_name, args) VALUES ('opsee', 'deliver_notification', jsonb_build_object('notification_id', %s::text))",
                         message)  # fmt: skip
            deadline = time.monotonic() + 30
            tried = None
            while time.monotonic() < deadline and not tried:
                time.sleep(0.3)
                tried = conn.execute("SELECT last_error FROM notifications WHERE last_error IS NOT NULL").fetchone()
            assert tried == ("no n8n address is configured",)
        ready = 0
        while time.monotonic() < deadline and not ready:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz") as answer:
                    ready = answer.status
            except OSError:
                time.sleep(0.2)  # the worker can be faster than the API
        assert ready == 200
        for address in (api_metrics, worker_metrics):
            with urllib.request.urlopen(f"http://127.0.0.1:{address}/metrics") as answer:
                assert b"opsee_jobs_total" in answer.read()
        with urllib.request.urlopen(
            f"http://127.0.0.1:{worker_metrics}/metrics"
        ) as answer:  # measured at start, not a minute later
            assert b'opsee_open_incidents{severity="critical"} 0.0' in answer.read()
    finally:
        for process in processes:
            process.send_signal(signal.SIGTERM)
        codes = [p.wait(timeout=30) for p in processes]
        logs = [p.stdout.read().decode() if p.stdout else "" for p in processes]
        with psycopg.connect("dbname=postgres", autocommit=True) as conn:
            conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    assert codes[0] in (0, -signal.SIGTERM), logs  # uvicorn finishes its requests, then repeats the signal
    assert codes[1] == 0, logs
    assert all(json.loads(line) for text in logs for line in text.splitlines())
