#!/usr/bin/env python3
"""Publication gate: look through the complete Git history before anything becomes public.

Covers every version of every file, every path and every commit message, on all branches and tags.
Needs `detect-secrets` (pip) and secretlint (`npm ci --ignore-scripts` in this folder).
Light enough for one laptop, but it is normally run in CI or a cloud workspace.
"""

import json
import pathlib
import re
import subprocess
import sys
import tempfile

from detect_secrets import SecretsCollection
from detect_secrets.settings import default_settings

HERE = pathlib.Path(__file__).resolve().parent
ROOT = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE.parents[1]
KNOWN = json.loads((HERE / "reviewed-findings.json").read_text(encoding="utf-8"))
PATTERNS = {
    "email address": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    "Windows user folder": r"(?i)\b[A-Z]:\\+Users\\+(?!<)[^\\\s]+",
    "Unix home folder": r"/home/(?!claude\b)[a-z][\w-]+|/Users/[A-Za-z][\w-]+",
    "phone number": r"(?<![\w.:-])(?:\+\d{1,3}[ -]?)?[6-9]\d{4}[ -]?\d{5}(?![\w.-])",
    "private address": r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.])",
    "chat or bot link": r"(?:hooks\.slack\.com|discord(?:app)?\.com/api/webhooks|t\.me/|api\.telegram\.org)",
}
FORBIDDEN = re.compile(r"(^|/)(\.env(?!\.example)[^/]*|secrets/.*|.*\.(pem|key|p12|pfx|tfstate.*|dump|sql\.gz|sqlite3?|db))$")
open_findings: list[str] = []
reviewed: dict[tuple[str, str, str], set[int]] = {}


def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True).stdout


def report(kind: str, path: str, line: int, text: str) -> None:
    """A finding is closed only by an exact, explained entry in reviewed-findings.json.

    Entries match the kind, the file and the text, never a line number, so lines added above do
    not matter. A new secret on the same line still counts, because its text differs.
    """
    for item in KNOWN:
        if item["kind"] == kind and item["path"] == path and item["contains"] in text:
            reviewed.setdefault((kind, path, item["reason"]), set()).add(line)
            return
    open_findings.append(f"{kind}: {path}:{line}: {text.strip()[:140]}")


def main() -> None:
    blobs: dict[str, str] = {}
    for row in git("rev-list", "--objects", "--all").decode().splitlines():
        sha, _, path = row.partition(" ")
        if path and git("cat-file", "-t", sha).strip() == b"blob":
            blobs[sha] = path
            if FORBIDDEN.search(path):
                report("forbidden file", path, 0, path)
    commits = git("log", "--all", "--format=%H").decode().split()
    with tempfile.TemporaryDirectory() as tmp:
        files: dict[pathlib.Path, str] = {}
        for sha, path in blobs.items():
            target = pathlib.Path(tmp) / sha / pathlib.Path(path).name
            target.parent.mkdir()
            target.write_bytes(git("cat-file", "blob", sha))
            files[target] = path
        for commit in commits:
            target = pathlib.Path(tmp) / f"commit-{commit}.txt"
            target.write_bytes(git("log", "-1", "--format=%B", commit))
            files[target] = f"message of {commit[:7]}"

        def line_of(file: pathlib.Path, number: int) -> str:
            lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
            return lines[number - 1] if 0 < number <= len(lines) else ""

        with default_settings():
            for file, path in files.items():
                found = SecretsCollection()
                found.scan_file(str(file))
                for _, secret in found:
                    report(f"detect-secrets {secret.type}", path, secret.line_number, line_of(file, secret.line_number))

        config = pathlib.Path(tmp) / ".secretlintrc.json"
        config.write_text(json.dumps({"rules": [{"id": "@secretlint/secretlint-rule-preset-recommend"}]}))
        result = subprocess.run(
            [
                str(HERE / "node_modules/.bin/secretlint"),
                "--secretlintrc",
                str(config),
                "--format",
                "json",
                "--no-gitignore",
                f"{tmp}/**/*",
            ],
            cwd=HERE,
            capture_output=True,
            text=True,
        )
        if result.returncode not in (0, 1) or not result.stdout.strip().startswith("["):
            sys.exit(f"secretlint did not run: exit {result.returncode}\n{result.stdout}{result.stderr}")
        checked = json.loads(result.stdout)
        for item in checked:
            for message in item["messages"]:
                file, number = pathlib.Path(item["filePath"]), message["loc"]["start"]["line"]
                report(f"secretlint {message['ruleId'].split('/')[-1]}", files[file], number, line_of(file, number))

        for file, path in files.items():
            for number, line in enumerate(file.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                for kind, pattern in PATTERNS.items():
                    for match in re.finditer(pattern, line):
                        report(kind, path, number, match[0])

    for (kind, path, reason), lines in sorted(reviewed.items()):
        print(f"  reviewed  {kind}: {path} (one sentence; line {', '.join(map(str, sorted(lines)))} over time): {reason}")
    unused = [k["path"] for k in KNOWN if not any((k["kind"], k["path"], k["reason"]) == r for r in reviewed)]
    if unused and ROOT == HERE.parents[1]:
        open_findings.append(f"reviewed entry no longer matches anything, remove it: {unused}")
    print(f"  scanned {len(blobs)} file versions and {len(commits)} commit messages; secretlint reported on {len(checked)} files")
    people = sorted(set(git("log", "--all", "--format=%an <%ae>%n%cn <%ce>").decode().splitlines()))
    print("  commit identities:", "; ".join(people))
    for finding in sorted(set(open_findings)):
        print("  OPEN  ", finding)
    print(f"RESULT open findings={len(set(open_findings))}")
    sys.exit(1 if open_findings else 0)


if __name__ == "__main__":
    main()
