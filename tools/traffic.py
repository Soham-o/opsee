"""Sends about twelve requests per second to the demo services on this computer, so that their health can be measured.

Without traffic OP.see calls a new version "unknown" and lets the deployment fail at its deadline, never succeed.
"""

import itertools
import time
import urllib.error
import urllib.request

PORTS = {"payments": (30081, 30082, 30083), "orders": (30091, 30092, 30093)}
PLACES = [(service, port) for service, ports in PORTS.items() for port in ports]


def main() -> None:
    print("sending traffic; stop with Ctrl+C")
    for service, port in itertools.cycle(PLACES):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/{service}/00000000-0000-4000-8000-000000000000", timeout=2).read()
        except (urllib.error.URLError, OSError):
            pass  # "404, no such order" is the healthy answer
        time.sleep(0.08)


if __name__ == "__main__":
    main()
