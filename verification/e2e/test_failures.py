"""Phase 8: every part is stopped during a release, the cluster is rebuilt, and a backup is restored."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request

import psycopg
import pytest
from stack import ROOT, Stack, kubectl, run, wait

LIMIT = 600  # NFR-2: ten minutes after the part is back


def outcome(stack: Stack, digest: str) -> tuple[str, float]:
    started = time.monotonic()
    release = stack.release(digest, "promoting", "evidence_failed", "blocked", seconds=LIMIT)
    done = stack.deployed(release, "dev", "succeeded", "failed", seconds=LIMIT)
    return str(done["status"]), time.monotonic() - started


def test_a_first_version_is_there(stack: Stack) -> None:
    assert outcome(stack, stack.build("payments"))[0] == "succeeded"


def pause(stack: Stack, name: str, how: str) -> None:
    os.killpg(stack.processes[name].pid, __import__("signal").SIGSTOP if how == "stop" else __import__("signal").SIGCONT)


@pytest.mark.parametrize("part", ["github", "argocd-controller", "argocd-server", "argocd-repo", "redis", "prometheus", "worker"])
def test_a_part_hangs_for_a_while_during_a_release(stack: Stack, part: str) -> None:
    """The process still exists and accepts connections, but nothing answers. That is harder than a clean stop."""
    digest = stack.build("payments")
    pause(stack, part, "stop")
    stack.job("reconcile_github")
    time.sleep(12)
    during = stack.sql(
        "SELECT d.status::text AS s FROM deployments d JOIN artifacts a ON a.id = d.artifact_id WHERE a.digest = %s", digest
    )
    if part != "redis":  # Argo CD works for a while without its cache
        assert not during or during[0]["s"] != "succeeded"
    pause(stack, part, "continue")
    status, seconds = outcome(stack, digest)
    print(f"{part}: {status} after {seconds:.0f} s")
    assert status == "succeeded"
    assert stack.running("payments", "dev") == {digest}


def test_the_database_restarts_during_a_release(stack: Stack) -> None:
    digest = stack.build("payments")
    stack.job("reconcile_github")
    time.sleep(1)
    subprocess.run(
        [
            "su",
            "postgres",
            "-c",
            "/usr/lib/postgresql/16/bin/pg_ctl -D /tmp/pgt -m immediate -w restart -o '-p 5544 -k /tmp' -l /tmp/pg.log",
        ],
        check=True,
        capture_output=True,
    )
    # The worker ends by itself when its database is gone, and Compose starts it again. This test does the same.
    wait("the end of the worker", lambda: stack.processes["worker"].poll() is not None, 60)
    assert stack.processes.pop("worker").returncode == 1
    stack.start_worker()
    wait("the API", lambda: urllib.request.urlopen(stack.url + "/readyz").status == 200, 60)
    status, seconds = outcome(stack, digest)
    print(f"database: {status} after {seconds:.0f} s")
    assert status == "succeeded"


def test_the_cluster_is_rebuilt_from_git(stack: Stack) -> None:
    """Nothing is done by hand: the same bootstrap runs again, and Argo CD restores what Git asks for."""
    before = stack.running("payments", "dev")
    kubectl("delete", "applications.argoproj.io", "--all", "-n", "argocd", "--wait=false", ok=False)
    kubectl("delete", "namespace", "dev", "staging", "prod-sim", "--wait=true", "--timeout=120s")
    assert stack.running("payments", "dev") == set()
    started = time.monotonic()
    stack.prepare_cluster()
    wait("the same version", lambda: stack.running("payments", "dev") == before, 180)
    print(f"rebuilt after {time.monotonic() - started:.0f} s")


def test_a_backup_is_complete_and_usable(stack: Stack) -> None:
    file, target = stack.folder / "backup.dump", f"{stack.name}_restored"
    env = {"PG_BIN": "/usr/lib/postgresql/16/bin"}
    tool = [sys.executable, str(ROOT / "tools/backup.py")]
    run(*tool, "create", str(file), "--dsn", f"dbname={stack.name}", **env)
    with psycopg.connect("dbname=postgres", autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{target}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{target}"')
    try:
        print(run(*tool, "restore", str(file), "--dsn", f"dbname={target}", **env))
        refused = subprocess.run(
            [*tool, "restore", str(file), "--dsn", f"dbname={target}"],
            env={**os.environ, **env},
            capture_output=True,
            text=True,
            check=False,
        )
        assert "not empty" in refused.stderr
        with psycopg.connect(f"dbname={target}") as conn:
            # The rules came back too, not only the rows.
            with pytest.raises(psycopg.errors.RestrictViolation):
                conn.execute("DELETE FROM audit_events")
            conn.rollback()
            known = {r[0] for r in conn.execute("SELECT hash FROM audit_events")}
        # Git names the newest audit entry of each deployment, so it can show whether a backup is too old or was replaced.
        commits = stack.git("log", "--format=%B", "main")
        heads = [line.split(": ")[1] for line in commits.splitlines() if line.startswith("Opsee-Audit-Head: ")]
        assert heads
        assert set(heads) <= known
    finally:
        with psycopg.connect("dbname=postgres", autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{target}" WITH (FORCE)')


def test_a_release_is_one_trace(stack: Stack) -> None:
    if not stack.tracing:
        pytest.skip("needs Jaeger")
    release = stack.sql("SELECT correlation_id FROM releases ORDER BY created_at DESC LIMIT 1")[0]["correlation_id"]

    def spans() -> set[str]:
        with urllib.request.urlopen(f"http://127.0.0.1:16686/api/traces/{str(release).replace('-', '')}") as answer:
            return {s["operationName"] for t in json.loads(answer.read())["data"] for s in t["spans"]}

    wanted = {"job collect_evidence", "job evaluate_deployment", "job apply_gitops", "job watch_deployment"}
    assert wait("the trace", lambda: wanted <= spans(), 30)
