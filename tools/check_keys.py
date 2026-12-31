"""Do the real GitHub keys work, and can they do only what they should? Run it in the folder of OP.see:

    python3 tools/check_keys.py

Needs only Python 3.10 and the `openssl` command: no Docker, no database. It reads `.env` and `secrets/`, asks GitHub a few
questions, and changes nothing. Each App's one-hour token is given back at the end. No key, token or secret is ever printed.
"""

import base64
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

HERE = pathlib.Path(__file__).parents[1]
API, WEB = os.environ.get("CHECK_API", "https://api.github.com"), os.environ.get("CHECK_WEB", "https://github.com")
READ = dict.fromkeys(("actions", "checks", "contents", "metadata", "pull_requests"), "read")
APPS = {
    "opsee-reader": ("OPSEE_READER_APP_ID", "reader_app.pem", READ, {"opsee-demo-payments", "opsee-demo-orders"}),
    "opsee-deployer": ("OPSEE_DEPLOYER_APP_ID", "deployer_app.pem", {"contents": "write", "metadata": "read"}, {"opsee-gitops"}),
}
failed = 0


def say(ok: bool, text: str) -> bool:
    global failed
    failed += not ok
    print("ok  " if ok else "FAIL", text)
    return ok


def ask(method: str, address: str, bearer: str = "", form: dict[str, str] | None = None) -> tuple[int, Any]:
    head = {"Accept": "application/json", "User-Agent": "opsee-check", **({"Authorization": f"Bearer {bearer}"} if bearer else {})}
    data = urllib.parse.urlencode(form).encode() if form else None
    try:
        with urllib.request.urlopen(urllib.request.Request(address, data, head, method=method), timeout=20) as answer:  # noqa: S310
            return answer.status, json.loads(answer.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, {}
    except (urllib.error.URLError, TimeoutError, ValueError):
        return 0, {}


def signed(app_id: str, key: pathlib.Path) -> str:
    def part(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    now = int(time.time())
    text = (
        part(b'{"alg":"RS256","typ":"JWT"}') + "." + part(json.dumps({"iat": now - 30, "exp": now + 300, "iss": app_id}).encode())
    )
    run = subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(key)], input=text.encode(), capture_output=True, check=False)
    return f"{text}.{part(run.stdout)}" if run.returncode == 0 else ""


def check_app(name: str, env: dict[str, str]) -> None:
    variable, file, permissions, repositories = APPS[name]
    key = HERE / "secrets" / file
    if not say(bool(env.get(variable)) and key.is_file(), f"{name}: App ID in .env and key in secrets/{file}"):
        return
    if not re.fullmatch("[0-9]+", env[variable]):
        say(False, f"{name}: {variable} in .env must be only digits, without brackets or quotes")
        return
    proof = signed(env[variable], key)
    if not say(bool(proof), f"{name}: openssl can use the key"):
        return
    status, app = ask("GET", f"{API}/app", proof)
    if not say(
        status == 200,
        f"{name}: GitHub accepts App ID and key" + ("" if status == 200 else f" (HTTP {status}: do they belong together?)"),
    ):
        return
    status, places = ask("GET", f"{API}/app/installations", proof)
    if not say(status == 200 and len(places) == 1, f"{name}: installed once"):
        return
    allowed = places[0].get("permissions", {})
    say(
        allowed == permissions,
        f"{name}: permissions are exactly {permissions}" + ("" if allowed == permissions else f", but found {allowed}"),
    )
    status, made = ask("POST", f"{API}/app/installations/{places[0]['id']}/access_tokens", proof)
    if not say(status == 201, f"{name}: gets a one-hour token"):
        return
    _, found = ask("GET", f"{API}/installation/repositories?per_page=100", made["token"])
    names = {r["name"] for r in found.get("repositories", [])}
    say(
        names == repositories,
        f"{name}: reaches only {sorted(repositories)}" + ("" if names == repositories else f", but found {sorted(names)}"),
    )
    if name == "opsee-reader":
        for repository in sorted(names & repositories):
            status, runs = ask(
                "GET",
                f"{API}/repos/{app['owner']['login']}/{repository}/actions/runs?branch=main&event=push&per_page=1",
                made["token"],
            )
            last = (runs.get("workflow_runs") or [{}])[0]
            say(status == 200 and bool(last), f"{name}: reads builds of {repository}; the last one: {last.get('conclusion')}")
    say(ask("DELETE", f"{API}/installation/token", made["token"])[0] == 204, f"{name}: token given back")


def check_sign_in(env: dict[str, str]) -> None:
    file = HERE / "secrets/oauth_client"
    client, secret = env.get("OPSEE_OAUTH_CLIENT_ID", ""), file.read_text(encoding="utf-8").strip() if file.is_file() else ""
    if not say(bool(client and secret), "sign-in: client ID in .env and secret in secrets/oauth_client"):
        return
    form = {"client_id": client, "client_secret": secret, "code": "this-is-only-a-test"}
    _, answer = ask("POST", f"{WEB}/login/oauth/access_token", form=form)
    # GitHub looks at ID and secret first. If it complains about the made-up code, both were right.
    say(
        answer.get("error") == "bad_verification_code",
        f"sign-in: GitHub knows client ID and secret (it answered: {answer.get('error', 'nothing')})",
    )


def main() -> int:
    env = {}
    file = HERE / ".env"
    for line in file.read_text(encoding="utf-8-sig").splitlines() if file.is_file() else []:
        name, found, value = line.partition("=")
        if found and not line.startswith("#"):
            env[name.strip()] = value.strip().strip("\"'")
    for name in APPS:
        check_app(name, env)
    check_sign_in(env)
    print("everything is right" if not failed else f"{failed} things are wrong")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
