from __future__ import annotations

import os
import pathlib
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator

import pytest

sys.path[:0] = [str(pathlib.Path(__file__).parent), str(pathlib.Path(__file__).parents[2] / "src")]

from stack import PORTS, Stack


class Traffic(threading.Thread):
    """About three real requests per second to every service in every environment."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.active = True

    def run(self) -> None:
        while self.active:
            for service, places in PORTS.items():
                for port in places.values():
                    try:
                        urllib.request.urlopen(
                            f"http://127.0.0.1:{port}/{service}/00000000-0000-4000-8000-000000000000", timeout=1
                        ).read()
                    except (urllib.error.URLError, OSError):
                        pass  # 404 is the normal answer; what matters is measured by Prometheus
            time.sleep(0.25)


@pytest.fixture(scope="session")
def stack() -> Iterator[Stack]:
    folder = pathlib.Path(os.environ.get("E2E_FOLDER", "/tmp/e2e"))
    shutil.rmtree(folder, ignore_errors=True)
    made = Stack(folder, metrics=True)
    traffic = Traffic()
    try:
        made.up()
        traffic.start()
        yield made
    finally:
        traffic.active = False
        if os.environ.get("E2E_KEEP") != "1":
            made.down()
