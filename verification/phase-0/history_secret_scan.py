#!/usr/bin/env python3
"""Scan every version of every file in the local Git history for secrets (detect-secrets).

This is one of the two tools the publication gate asks for. It is not proof that nothing is there.
"""

import collections, pathlib, subprocess, sys, tempfile
from detect_secrets import SecretsCollection
from detect_secrets.settings import default_settings

ROOT = pathlib.Path(__file__).resolve().parents[2]
git = lambda *a: subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, check=True).stdout

blobs = collections.OrderedDict()
for line in git("rev-list", "--objects", "--all").decode().splitlines():
    sha, _, path = line.partition(" ")
    if path and git("cat-file", "-t", sha).strip() == b"blob":
        blobs[sha] = path
found = 0
with tempfile.TemporaryDirectory() as tmp, default_settings():
    for sha, path in blobs.items():
        f = pathlib.Path(tmp) / (sha + pathlib.Path(path).suffix)
        f.write_bytes(git("cat-file", "blob", sha))
        col = SecretsCollection()
        col.scan_file(str(f))
        for _, s in col:
            found += 1
            print(f"  review: {path} line {s.line_number} ({s.type}) in blob {sha[:10]}")
print(f"RESULT {len(blobs)} file versions, {found} findings to review")
sys.exit(1 if found else 0)
