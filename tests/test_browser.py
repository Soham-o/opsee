"""The built dashboard in a real browser, on a server with real data and the real security headers."""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import threading
import time

import pytest
import uvicorn
from conftest import Rig

from opsee.api import create_app

DASHBOARD = pathlib.Path(__file__).parents[1] / "dashboard"
CHROMIUM = os.environ.get("TEST_CHROMIUM", "/opt/pw-browsers/chromium")


@pytest.mark.skipif(
    not (DASHBOARD / "dist/index.html").exists() or not os.path.exists(CHROMIUM) or not shutil.which("node"),
    reason="needs a built dashboard and Chromium",
)
def test_every_page_in_a_browser(rig: Rig, tmp_path: pathlib.Path) -> None:
    pictures = pathlib.Path(os.environ.get("TEST_PICTURES", str(tmp_path)))
    rig.settings_change(static_dir=str(DASHBOARD / "dist"))
    rig.setup()
    rig.setup(service="payments", repo_id=78)
    soham, mia = rig.person("soham", "release_manager", "developer"), rig.person("mia", "release_manager")
    good = rig.release()
    for environment in ("dev", "staging"):
        rig.promote(soham, good, environment)
    first = rig.promote(soham, good, "prod-sim")
    rig.approve(mia, first)
    rig.run()
    bad = rig.release()
    for environment in ("dev", "staging"):
        rig.promote(soham, bad, environment)
    rig.world.scans[good["digest"]] = {"critical": 1, "needs_attention": ["CRITICAL CVE-0 x"]}
    rig.approve(mia, rig.promote(soham, bad, "prod-sim"))
    rig.world.unhealthy.add(bad["digest"])
    rig.run()
    rig.release(repo_id=78, service="payments", scan={"critical": 2, "needs_attention": ["CRITICAL CVE-1 x"]})
    third = rig.release(scan={"high": 1, "needs_attention": ["HIGH CVE-2 x"]})
    for environment in ("dev", "staging"):
        rig.promote(soham, third, environment)
    rig.promote(soham, third, "prod-sim")
    waiting = rig.sql("SELECT id FROM approval_requests WHERE status = 'pending' AND kind = 'production_promotion'")[0]["id"]

    server = uvicorn.Server(uvicorn.Config(create_app(rig.ctx, rig.sign_in), port=0, log_level="error"))  # type: ignore[arg-type]
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        cookie = mia.client.cookies["opsee"]
        pages = [
            "/",
            f"/releases/{third['id']}",
            f"/releases/{bad['id']}",
            "/approvals",
            f"/approvals/{waiting}",
            "/incidents",
            "/report",
            "/nowhere",
        ]
        run = subprocess.run(["node", str(DASHBOARD / "tests/browser.mjs"), f"http://127.0.0.1:{port}", cookie, str(pictures), CHROMIUM, *pages],
                             capture_output=True, text=True, check=False, timeout=180)  # fmt: skip
        assert run.returncode == 0, run.stdout + run.stderr
    finally:
        server.should_exit = True
        thread.join()
