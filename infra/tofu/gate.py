"""Lets OpenTofu change something only with a plan that was reviewed.

    python infra/tofu/gate.py plan github      writes github/change.plan and github/approved-plan.json
    (commit approved-plan.json, open a pull request, read the summary, merge)
    python infra/tofu/gate.py apply github     applies change.plan, if main holds its exact hash

The plan file itself is encrypted and stays on this computer. A new plan has a new hash, so an approval cannot be reused.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import subprocess
import sys
from typing import Any

HERE = pathlib.Path(__file__).parent


def tofu(folder: pathlib.Path, *command: str, capture: bool = True) -> str:
    run = subprocess.run(["tofu", *command], cwd=folder, capture_output=capture, text=True, check=False)
    if run.returncode:
        sys.exit(f"tofu {command[0]} failed\n{run.stderr or ''}")
    return run.stdout or ""


def fingerprint(plan: pathlib.Path) -> str:
    return hashlib.sha256(plan.read_bytes()).hexdigest()


def summary(content: dict[str, Any]) -> list[str]:
    found = []
    for change in content.get("resource_changes", []):
        actions = "+".join(change["change"]["actions"])
        if change["change"].get("importing"):
            actions = f"import, {actions}"
        if actions != "no-op":
            found.append(f"{actions}: {change['address']}")
    return sorted(found)


def plan(folder: pathlib.Path) -> None:
    file = folder / "change.plan"
    file.unlink(missing_ok=True)
    tofu(folder, "plan", "-input=false", f"-out={file.name}")
    content = json.loads(tofu(folder, "show", "-json", file.name))
    record = {"sha256": fingerprint(file), "changes": summary(content)}
    (folder / "approved-plan.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record, indent=2))


def apply(folder: pathlib.Path, branch: str) -> None:
    file = folder / "change.plan"
    if not file.exists():
        sys.exit("refused: there is no saved plan")
    where = subprocess.run(
        ["git", "-C", str(folder), "rev-parse", "--show-prefix"], capture_output=True, text=True, check=True
    ).stdout.strip()
    shown = subprocess.run(
        ["git", "-C", str(folder), "show", f"{branch}:{where}approved-plan.json"], capture_output=True, text=True, check=False
    )
    if shown.returncode:
        sys.exit(f"refused: {branch} holds no approved plan")
    approved = json.loads(shown.stdout)
    if approved["sha256"] != fingerprint(file):
        sys.exit("refused: this is not the plan that was approved")
    changes = summary(json.loads(tofu(folder, "show", "-json", file.name)))
    if changes != approved["changes"]:
        sys.exit("refused: the approved summary does not describe this plan")
    if any("delete" in c for c in changes):
        sys.exit("refused: this plan deletes something. Do that by hand, after a backup")
    tofu(folder, "apply", "-input=false", file.name, capture=False)
    file.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["plan", "apply"])
    parser.add_argument("folder")
    parser.add_argument("--branch", default="origin/main", help="where approvals are merged")
    arguments = parser.parse_args()
    folder = (HERE / arguments.folder).resolve()
    if arguments.action == "plan":
        plan(folder)
    else:
        apply(folder, arguments.branch)


if __name__ == "__main__":
    main()
