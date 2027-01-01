"""Asks every live connection once, from inside the worker, before the first deployment: make preflight

Changes nothing and prints no secret. "skip" means: not set up, and not needed for everything.
"""

import sys
from collections.abc import Callable

import httpx2

from opsee.adapters.github import GitHubApp, GitHubGitOps
from opsee.adapters.http import Http
from opsee.adapters.runtime import ArgoCd
from opsee.config import load

APPS = [f"{service}-{place}" for service in ("payments", "orders") for place in ("dev", "staging", "prod-sim")]
settings = load()
failed = 0


def check(name: str, ready: object, question: Callable[[], str]) -> None:
    global failed
    if not ready:
        print(f"skip  {name}: not set up")
        return
    try:
        print(f"ok    {name}: {question()}")
    except Exception as error:
        failed += 1
        print(f"FAIL  {name}: {type(error).__name__}: {str(error)[:200]}")


def argocd() -> str:
    client = ArgoCd(Http(settings.argocd_url), settings.argocd_token.get_secret_value())
    states = {app: client.state(app) for app in APPS}
    late = [app for app, state in states.items() if not state.synced]
    if late:
        raise RuntimeError(f"not in sync: {', '.join(late)}")
    return f"{len(states)} applications in sync"


def prometheus() -> str:
    found = httpx2.get(f"{settings.prometheus_url}/api/v1/query", params={"query": 'up{job="opsee"}'}, timeout=10).json()["data"][
        "result"
    ]
    up = {r["metric"]["component"] for r in found if r["value"][1] == "1"}
    if up != {"api", "worker"}:
        raise RuntimeError(f"it can read only {sorted(up) or 'nothing'} of OP.see; wait half a minute and try again")
    return "it reads the API and the worker"


def gitops() -> str:
    app = GitHubApp(Http(settings.github_api_url), settings.deployer_app_id, settings.deployer_app_key.get_secret_value())
    client = GitHubGitOps(app, settings.gitops_repository, settings.gitops_branch)
    running = {name: client.read(f"apps/{name}.yaml").digest for name in APPS}
    return ", ".join(f"{name} {digest[7:19]}" for name, digest in running.items() if digest) or "readable, no version deployed yet"


def reader() -> str:
    app = GitHubApp(Http(settings.github_api_url), settings.reader_app_id, settings.reader_app_key.get_secret_value())
    for service in ("payments", "orders"):
        app.call("GET", f"Soham-o/opsee-demo-{service}", "/actions/runs?per_page=1")
    return "both demo services are readable"


def messages() -> str:
    status = httpx2.post(f"{settings.n8n_url}/webhook/opsee", json={}, timeout=10).status_code
    if status != 401:
        raise RuntimeError(f"expected a refusal (401) of an unsigned message, got {status}; run `make messages`")
    return "the workflow is active and refuses unsigned messages"


check("GitHub, opsee-reader", settings.reader_app_id, reader)
check("GitHub, opsee-deployer", settings.deployer_app_id, gitops)
check("Argo CD", settings.argocd_token.get_secret_value(), argocd)
check("Prometheus", settings.prometheus_url, prometheus)
check("n8n", settings.n8n_url, messages)
print("ready" if not failed else f"{failed} connections do not work yet")
sys.exit(1 if failed else 0)
