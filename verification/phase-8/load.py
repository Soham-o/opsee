"""Load test on a real PostgreSQL: webhook bursts, and reading with 1,000 stored releases.

python verification/phase-8/load.py        prints the numbers and compares them with the targets
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import hmac
import json
import pathlib
import statistics
import subprocess
import sys
import time
import uuid

import httpx2

ROOT = pathlib.Path(__file__).parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import psycopg  # noqa: E402
from conftest import READER_KEY, Rig, fresh  # noqa: E402

from opsee import cli  # noqa: E402
from opsee.config import Settings  # noqa: E402

RELEASES, WEBHOOKS, READS = 1000, 1000, 2000


def fill(rig: Rig) -> None:
    """Releases with everything a real one has, made through the normal code."""
    rig.setup()
    manager, second = rig.person("a", "release_manager"), rig.person("b", "release_manager")
    for number in range(RELEASES):
        release = rig.release(scan={"critical": 1} if number % 10 == 9 else None)
        if number % 10 < 3:
            rig.promote(manager, release, "dev")
        if number % 50 == 0:
            rig.promote(manager, release, "staging")
            rig.approve(second, rig.promote(manager, release, "prod-sim"))
            rig.run()


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[int(len(values) * share) - 1] * 1000


def main() -> int:
    template = "opsee_load_template"
    with psycopg.connect("dbname=postgres", autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{template}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{template}"')
    cli.do_migrate(Settings(database_url=f"dbname={template}"))
    results: dict[str, object] = {}
    with fresh(template) as rig:
        started = time.monotonic()
        fill(rig)
        results["filling"] = f"{RELEASES} releases in {time.monotonic() - started:.0f} s"
        viewer = rig.person("v", "viewer")
        cookie = f"opsee={viewer.client.cookies['opsee']}"
        env = {
            "OPSEE_DATABASE_URL": rig.dsn,
            "OPSEE_SECURE_COOKIES": "false",
            "OPSEE_READER_WEBHOOK_SECRET": READER_KEY,
            "PYTHONPATH": str(ROOT / "src"),
        }
        import os

        server = subprocess.Popen(
            [sys.executable, "-m", "opsee.cli", "api", "--port", "9280"], env={**os.environ, **env}, stdout=subprocess.DEVNULL
        )
        try:
            client = httpx2.Client(base_url="http://127.0.0.1:9280", timeout=30, limits=httpx2.Limits(max_connections=50))
            for _ in range(100):
                try:
                    if client.get("/readyz").status_code == 200:
                        break
                except httpx2.HTTPError:
                    time.sleep(0.2)
            release = rig.sql(
                "SELECT r.id FROM releases r JOIN deployments d ON d.release_id = r.id JOIN environments e ON e.id = d.environment_id WHERE e.is_production LIMIT 1"
            )[0]["id"]

            def webhook(number: int) -> float:
                body = json.dumps(
                    {
                        "action": "completed",
                        "repository": {"id": 77},
                        "workflow_run": {"id": 10**6 + number},
                        "padding": "x" * 15000,
                    }
                ).encode()
                headers = {
                    "X-Hub-Signature-256": "sha256=" + hmac.new(READER_KEY.encode(), body, hashlib.sha256).hexdigest(),
                    "X-GitHub-Event": "workflow_run",
                    "X-GitHub-Delivery": str(uuid.uuid4()),
                }
                begin = time.perf_counter()
                assert client.post("/api/v1/webhooks/github", content=body, headers=headers).status_code == 202
                return time.perf_counter() - begin

            def read(path: str) -> float:
                begin = time.perf_counter()
                assert client.get(f"/api/v1{path}", headers={"Cookie": cookie}).status_code == 200
                return time.perf_counter() - begin

            with concurrent.futures.ThreadPoolExecutor(20) as pool:
                begin = time.monotonic()
                times = list(pool.map(webhook, range(WEBHOOKS)))
                results["webhooks"] = {
                    "p50_ms": round(statistics.median(times) * 1000, 1),
                    "p95_ms": round(percentile(times, 0.95), 1),
                    "per_second": round(WEBHOOKS / (time.monotonic() - begin)),
                    "at_once": 20,
                }
            targets = {"list": "/releases?limit=50", "detail": f"/releases/{release}", "timeline": f"/releases/{release}/timeline", "approvals": "/approvals", "incidents": "/incidents",
                       "audit": "/audit-events?limit=100", "report": "/reports/delivery"}  # fmt: skip
            with concurrent.futures.ThreadPoolExecutor(10) as pool:
                for name, path in targets.items():
                    times = list(pool.map(read, [path] * (READS // len(targets))))
                    results[f"read {name}"] = {
                        "p50_ms": round(statistics.median(times) * 1000, 1),
                        "p95_ms": round(percentile(times, 0.95), 1),
                        "at_once": 10,
                    }
            begin = time.perf_counter()
            read("/audit-events/verify")
            results["checking the whole audit chain"] = (
                f"{rig.sql('SELECT count(*) AS n FROM audit_events')[0]['n']} entries in {time.perf_counter() - begin:.2f} s"
            )
            status = pathlib.Path(f"/proc/{server.pid}/status").read_text(encoding="utf-8")
            results["memory of the API"] = f"{int(status.split('VmRSS:')[1].split()[0]) // 1024} MB"
        finally:
            server.terminate()
            server.wait()
    missed = [k for k, v in results.items() if isinstance(v, dict) and v["p95_ms"] > (1000 if k == "webhooks" else 300)]
    results["missed targets"] = missed
    print(json.dumps(results, indent=1))
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
