"""Runs inside the worker: from when on does a new pod answer every time?

In the first moment after "ready", k3s still applies the network rules to the new pod and takes the old one away. OP.see asks for the first
time five seconds after Argo CD says "Healthy", and then one refused connection fails the deployment. So every answer from then on must come.
"""

import time
import urllib.request

FROM, UNTIL = 5.0, 35.0
start = time.monotonic()
asked, missed = 0, []
while (now := time.monotonic() - start) < UNTIL:
    asked += 1
    try:
        urllib.request.urlopen("http://k3d-opsee-server-0:30081/readyz", timeout=3).read()
    except OSError as error:
        missed.append((round(now, 1), str(error)[:60]))
    time.sleep(0.1)
late = [m for m in missed if m[0] >= FROM]
print(f"{asked} questions, {len(missed)} without an answer, {len(late)} of them after {FROM:.0f} s: {missed}")
raise SystemExit(1 if late else 0)
