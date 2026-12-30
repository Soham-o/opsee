#!/usr/bin/env python3
"""Things that must stay equal across the separate repositories, and placeholders still to fill."""

import json
import pathlib
import re
import sys

R = pathlib.Path(__file__).resolve().parents[2] / "repos"
results: list[bool] = []


def check(name: str, ok: bool) -> None:
    results.append(ok)
    print(f"  {'pass' if ok else 'FAIL'}  {name}")


def same(a: str, b: str) -> bool:
    return (R / a).read_bytes() == (R / b).read_bytes()


check(
    "runtime.py is identical in both services",
    same("opsee-demo-payments/src/payments/runtime.py", "opsee-demo-orders/src/orders/runtime.py"),
)
check(
    "orders tests against the interface payments publishes now",
    same("opsee-demo-payments/openapi.json", "opsee-demo-orders/contracts/payments-openapi.json"),
)
bases = {
    re.search(r"^ARG BASE_IMAGE=(.+)$", (R / f"opsee-demo-{s}/Dockerfile").read_text(), re.M)[1] for s in ("payments", "orders")
}
check("both services use one base image, pinned by digest", len(bases) == 1 and "@sha256:" in bases.copy().pop())
workflow = (R / "opsee-workflows/.github/workflows/release-build.yml").read_text()
writes = {
    name: set(re.findall(r"^      ([a-z-]+): write", body, re.M))
    for name, body in re.findall(r"^  ([a-z-]+):\n((?:    .*\n|\n|  #.*\n)+)", workflow.split("\njobs:\n")[1], re.M)
}
check(
    "only publish and sign can write, each with its own rights",
    {k: v for k, v in writes.items() if v} == {"publish": {"packages"}, "sign": {"id-token", "attestations"}},
)
pins = {re.search(r"release-build\.yml@([0-9a-f]{40})", f.read_text())[1] for f in R.glob("opsee-demo-*/.github/workflows/ci.yml")}
check("both services pin the same workflow commit", len(pins) == 1)
check(
    "pull_request_target is not used", not any("pull_request_target" in f.read_text() for f in R.glob("*/.github/workflows/*.yml"))
)
check(
    "no expression inside shell code",
    not re.search(r"\$\{\{", "\n".join(re.findall(r"run: \|\n((?:          .*\n|\n)+)", workflow))),
)
jobs = re.findall(r"^  [a-z-]+:\n    name: (.+)$", workflow, re.M)
ruleset = json.loads((R.parent / "verification/phase-2/rulesets/opsee-demo-services.json").read_text())
required = next(x for x in ruleset["rules"] if x["type"] == "required_status_checks")["parameters"]["required_status_checks"]
check(
    "required checks are exactly the jobs that run on a pull request",
    {x["context"] for x in required} == {f"release-build / {j}" for j in jobs if not j.startswith(("Publish", "Sign"))},
)
check(
    "CI has no path filter, so required checks always report",
    not any(re.search(r"^\s*paths(-ignore)?:", f.read_text(), re.M) for f in R.glob("*/.github/workflows/*.yml")),
)
licences = {f.read_bytes() for f in [R.parent / "LICENSE", *(d / "LICENSE" for d in R.iterdir() if d.is_dir())]}
check("every repository has the same licence", len(licences) == 1)
for f in sorted(R.glob("*/.github/workflows/ci.yml")):
    if "@" + "0" * 40 in f.read_text():
        print(f"  open  {f.relative_to(R)}: the workflow commit is a placeholder until opsee-workflows exists")
print(f"RESULT passed={results.count(True)} failed={results.count(False)}")
sys.exit(0 if all(results) else 1)
