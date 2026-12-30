#!/usr/bin/env python3
"""Run the shell steps of release-build.yml for real, with good input and with attacks.

Steps are read from the workflow file itself, so this tests what CI will run. It does not test
GitHub's own behaviour (permissions, job conditions, artifact storage) or pushing to GHCR.
Container steps need Docker and are skipped, visibly, without it. BASE_IMAGE can replace the
pinned base image where Docker Hub cannot be reached.
"""

import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
REPOS = ROOT / "repos"
WORKFLOW = yaml.safe_load(
    (REPOS / "opsee-workflows/.github/workflows/release-build.yml").read_text(encoding="utf-8")
)
STEPS = {s["id"]: s for job in WORKFLOW["jobs"].values() for s in job["steps"] if "id" in s}
passed = failed = skipped = 0


def run(step: str, cwd: pathlib.Path, env: dict[str, str]) -> tuple[int, str]:
    script = cwd / f".step-{step}.sh"
    script.write_text(STEPS[step]["run"], encoding="utf-8")
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-euo", "pipefail", str(script)],
        cwd=cwd, env={**os.environ, **env}, capture_output=True, text=True,
    )
    script.unlink()
    return result.returncode, result.stdout + result.stderr


def check(name: str, result: tuple[int, str], ok: bool, why: str = "") -> None:
    """`why` must appear in the output, so a step cannot fail for an unrelated reason."""
    global passed, failed
    code, output = result
    if (code == 0) == ok and why in output:
        passed += 1
        print(f"  pass  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name} (exit {code})\n{output[-1500:]}")


def request(**changes: str) -> dict[str, str]:
    return {"SERVICE": "orders", "DOCKERFILE": "Dockerfile", "ALLOWED": "opsee-demo-orders opsee-demo-payments",
            "REPOSITORY": "someone/opsee-demo-orders", **changes}


def main() -> None:
    global skipped
    tmp = pathlib.Path(tempfile.mkdtemp())
    print("check-request")
    check("known repository", run("check-request", tmp, request()), True)
    check("unlisted repository", run("check-request", tmp, request(REPOSITORY="x/other")), False, "not on the list")
    check("part of a listed name", run("check-request", tmp, request(REPOSITORY="x/opsee-demo")), False, "not on the list")
    check("service of another repository", run("check-request", tmp, request(SERVICE="payments")), False, "does not match")
    check("shell code as service", run("check-request", tmp, request(SERVICE="a; touch pwned")), False, "invalid service")
    check("Dockerfile outside the repository", run("check-request", tmp, request(DOCKERFILE="a/../../x")), False, "invalid Dockerfile")
    check("absolute Dockerfile path", run("check-request", tmp, request(DOCKERFILE="/etc/passwd")), False, "invalid Dockerfile")

    print("check-pins")
    for service in ("payments", "orders"):
        check(f"{service} as committed", run("check-pins", REPOS / f"opsee-demo-{service}", {"DOCKERFILE": "Dockerfile"}), True)

    def pins(edit_file: str, old: str, new: str) -> tuple[int, str]:
        copy = pathlib.Path(tempfile.mkdtemp()) / "repo"
        shutil.copytree(REPOS / "opsee-demo-orders", copy, ignore=shutil.ignore_patterns(".venv", ".*_cache"))
        target = copy / edit_file
        text = target.read_text(encoding="utf-8")
        assert old in text, old
        target.write_text(text.replace(old, new), encoding="utf-8")
        return run("check-pins", copy, {"DOCKERFILE": "Dockerfile"})

    ci = ".github/workflows/ci.yml"
    pin = re.search(r"release-build\.yml(@[0-9a-f]{40})", (REPOS / "opsee-demo-orders" / ci).read_text())[1]
    check("workflow called by tag", pins(ci, pin, "@v1"), False, "not pinned")
    check("workflow called by branch", pins(ci, pin, "@main"), False, "not pinned")
    check("short commit", pins(ci, pin, "@1234567"), False, "not pinned")
    base = next(l for l in (REPOS / "opsee-demo-orders/Dockerfile").read_text().splitlines() if l.startswith("ARG BASE"))
    check("base image by tag", pins("Dockerfile", base, "ARG BASE_IMAGE=python:3.12-slim"), False, "base image")
    check("extra stage from another image", pins("Dockerfile", "USER 10001", "from alpine:latest\nUSER 10001"), False, "every stage")

    print("verify")
    image = tmp / "image.tar"
    image.write_bytes(b"tested image")
    good = hashlib.sha256(b"tested image").hexdigest()
    check("tested image", run("verify", tmp, {"EXPECTED": good}), True)
    check("missing hash", run("verify", tmp, {"EXPECTED": ""}), False, "no expected hash")
    image.write_bytes(b"swapped by another job")
    check("image swapped after testing", run("verify", tmp, {"EXPECTED": good}), False, "FAILED")

    print("count (temporary vulnerability report)")
    (tmp / "scan").mkdir()
    def counted(report: dict) -> tuple[int, str]:
        for name in ("base", "published"):
            (tmp / "scan" / f"{name}.json").write_text(json.dumps(report))
        return run("count", tmp, {"GITHUB_STEP_SUMMARY": str(tmp / "summary")})

    def vuln(number: int, severity: str, fixed: str = "") -> dict[str, str]:
        return {"VulnerabilityID": f"CVE-1-{number}", "PkgName": "p", "InstalledVersion": "1", "Severity": severity,
                **({"FixedVersion": fixed} if fixed else {})}

    found = [vuln(1, "CRITICAL"), vuln(2, "HIGH", "2"), vuln(2, "HIGH", "2"), vuln(3, "LOW")]
    check("counts severities and fixes once each", counted({"SchemaVersion": 2, "Results": [{"Vulnerabilities": found}]}), True,
          "CRITICAL 1 (fix available: 0), HIGH 1 (fix available: 1), MEDIUM 0 (fix available: 0), LOW 1")
    check("image without findings", counted({"SchemaVersion": 2, "Results": [{"Target": "x"}]}), True, "CRITICAL 0")
    check("empty scanner output is not zero findings", counted({}), False, "not a Trivy report")

    print("containers")
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode:
        skipped += 1
        print("  SKIPPED: Docker is not available")
    else:
        containers()
    print(f"RESULT passed={passed} failed={failed} skipped={skipped}")
    sys.exit(1 if failed else 0)


def containers() -> None:
    stand_in = os.environ.get("BASE_IMAGE")
    print(f"  base image: {stand_in or 'as pinned in the Dockerfile'}")
    for service in ("payments", "orders"):
        repo = pathlib.Path(tempfile.mkdtemp()) / "repo"
        shutil.copytree(REPOS / f"opsee-demo-{service}", repo, ignore=shutil.ignore_patterns(".venv", ".*_cache"))
        env = {"IMAGE": f"opsee-build:{service}", "SERVICE": service, "DOCKERFILE": "Dockerfile",
               "SOURCE": "https://example.invalid/repo", "COMMIT": "a" * 40, "GITHUB_OUTPUT": str(repo / "out")}
        if stand_in:
            file = repo / "Dockerfile"
            lines = file.read_text().splitlines()
            file.write_text("\n".join(f"ARG BASE_IMAGE={stand_in}" if l.startswith("ARG BASE") else l for l in lines) + "\n")
        check(f"{service}: build", run("build", repo, env), True)
        code, output = run("smoke", repo, env)
        check(f"{service}: starts read-only, without capabilities, in 96 MB", (code, output), True, "service.started")
        print("       ", next((l for l in output.splitlines() if l.startswith("memory")), "memory: ?"))
        check(f"{service}: save", run("save", repo, env), True)
        recorded = (repo / "out").read_text().strip().removeprefix("sha256=")
        check(f"{service}: saved image passes the publish check", run("verify", repo, {"EXPECTED": recorded}), True)
        for name, line, why in (("runs as root", "USER 0", "runs as"), ("starts unhealthy", "ENV FAULT_MODE=unhealthy", "503"),
                                ("ships with a test fault on", "ENV FAULT_MODE=errors", "errors")):
            bad = f"opsee-build:{service}-bad"
            subprocess.run(["docker", "build", "-q", "-t", bad, "-"], input=f"FROM opsee-build:{service}\n{line}\n",
                           text=True, check=True, capture_output=True)
            check(f"{service}: refused if it {name}", run("smoke", repo, {**env, "IMAGE": bad}), False, why)
            subprocess.run(["docker", "rmi", "-f", bad], capture_output=True)


if __name__ == "__main__":
    main()
