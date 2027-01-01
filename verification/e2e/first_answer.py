"""Runs inside the worker: how soon after "ready" does a new pod answer, and does it stay so?

k3s needs a moment to apply the network rules to a new pod. OP.see asks for the first time five seconds after Argo CD says "Healthy",
and then one refused connection fails the deployment. So the answer must come within five seconds, and then every time.
"""

import time
import urllib.request

LIMIT = 5.0
start = time.monotonic()


def answers() -> bool:
    try:
        return urllib.request.urlopen("http://k3d-opsee-server-0:30081/readyz", timeout=3).status == 200
    except OSError:
        return False


while not answers():
    if time.monotonic() - start > 60:
        raise SystemExit("no answer within 60 s")
    time.sleep(0.1)
first = time.monotonic() - start
later = []
for _ in range(60):
    time.sleep(0.5)
    later.append(answers())
print(f"first answer after {first:.1f} s, then {sum(later)} of {len(later)}")
raise SystemExit(0 if first < LIMIT and all(later) else 1)
