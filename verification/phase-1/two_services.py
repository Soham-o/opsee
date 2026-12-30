#!/usr/bin/env python3
"""Run payments and orders as two real processes and talk to them over HTTP.

Needs the packages from repos/opsee-demo-orders/requirements.txt. Uses about 150 MB of memory for
a few seconds. All data is synthetic.
"""

import contextlib
import os
import pathlib
import socket
import subprocess
import sys
import time
from collections.abc import Iterator

import httpx2

ROOT = pathlib.Path(__file__).resolve().parents[2] / "repos"
sys.path.insert(0, str(ROOT / "opsee-demo-orders/tools"))
from generate_orders import generate  # noqa: E402

results: list[bool] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    results.append(ok)
    print(f"  {'pass' if ok else 'FAIL'}  {name} {detail if not ok else ''}")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.contextmanager
def service(name: str, port: int, **env: str) -> Iterator[subprocess.Popen[str]]:
    process = subprocess.Popen(
        [sys.executable, "-m", name],
        env={**os.environ, "PYTHONPATH": str(ROOT / f"opsee-demo-{name}/src"), "PORT": str(port), **env},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for _ in range(100):
            with contextlib.suppress(httpx2.HTTPError):
                httpx2.get(f"http://127.0.0.1:{port}/version", timeout=1, trust_env=False)
                break
            if process.poll() is not None:
                raise RuntimeError(f"{name} stopped: {process.stdout.read() if process.stdout else ''}")
            time.sleep(0.1)
        else:
            raise RuntimeError(f"{name} did not start")
        yield process
    finally:
        process.terminate()
        process.wait(timeout=10)


def main() -> None:
    pay_port, order_port = free_port(), free_port()
    pay_url = f"http://127.0.0.1:{pay_port}"
    client = httpx2.Client(base_url=f"http://127.0.0.1:{order_port}", timeout=10, trust_env=False)
    orders = generate(seed=7, count=30)

    with service("orders", order_port, PAYMENTS_URL=pay_url, PAYMENTS_TIMEOUT_SECONDS="1"):
        print("payments is down")
        lost = client.post("/orders", json=orders[0])
        check("order fails clearly", lost.status_code == 503 and lost.json()["code"] == "payment_unknown", lost.text)
        check("orders itself stays ready", client.get("/readyz").status_code == 200)

        print("payments answers normally")
        with service("payments", pay_port) as payments:
            settled = client.post(lost.json()["retry"])
            check("the lost order is completed", settled.json()["status"] == "confirmed", settled.text)
            made = [client.post("/orders", json=o, headers={"X-Correlation-ID": "live-1"}) for o in orders[1:]]
            check(
                "29 synthetic orders are confirmed", all(m.status_code == 201 and m.json()["status"] == "confirmed" for m in made)
            )
            real = httpx2.get(f"{pay_url}/payments/{made[0].json()['payment_id']}", trust_env=False).json()
            check("amounts agree on both sides", real["amount_minor"] == made[0].json()["total_minor"], real)
            big = {
                "customer_ref": "SYNTHETIC-BIG",
                "currency": "INR",
                "lines": [{"sku": "DEMO-DESK", "quantity": 100, "unit_price_minor": 10_000}] * 2,
            }
            check("a large order is declined", client.post("/orders", json=big).json()["status"] == "payment_declined")
        log = payments.stdout.read() if payments.stdout else ""
        check("one correlation ID appears in the other service's log", '"correlation_id": "live-1"' in log)

        for mode, expected in (("errors", "status_500"), ("slow", "timeout")):
            print(f"payments runs with FAULT_MODE={mode}")
            with service("payments", pay_port, FAULT_MODE=mode, FAULT_DELAY_SECONDS="5"):
                healthy = httpx2.get(f"{pay_url}/healthz", trust_env=False)
                check("its health check still says ok", healthy.status_code == 200)
                started = time.monotonic()
                failed = client.post("/orders", json=orders[0])
                check(f"order fails clearly ({expected})", failed.status_code == 503, failed.text)
                check("within the timeout", time.monotonic() - started < 2.5)

        print("payments runs with FAULT_MODE=unhealthy")
        with service("payments", pay_port, FAULT_MODE="unhealthy"):
            check("readiness fails", httpx2.get(f"{pay_url}/readyz", trust_env=False).status_code == 503)

    print(f"RESULT passed={results.count(True)} failed={results.count(False)}")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
