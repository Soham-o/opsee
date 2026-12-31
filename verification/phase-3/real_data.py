"""Real builds, signatures and scans through OP.see's own code, up to the release decision.

    python verification/phase-3/real_data.py FOLDER

| Part | Here |
|---|---|
| Runs, jobs and commits | read live from GitHub's API by OP.see's reader; only the App sign-in is replaced |
| `gh attestation verify` | its genuine answers for our images, collected by GitHub Actions with OP.see's exact command |
| Trivy | its genuine reports with the real vulnerability database, collected in the same way |
| Tag to digest | the published digests; this workspace cannot reach the registry |

FOLDER holds SERVICE.json (Trivy), SERVICE-0..3.json (gh: provenance, SBOM, tests, scan) and version.json (Trivy).
The stand-ins for the two commands refuse any other command line, so a change in OP.see's code is noticed here.
"""

import dataclasses
import json
import os
import pathlib
import re
import sys
import tempfile
from typing import Any

ROOT = pathlib.Path(__file__).parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import conftest  # noqa: E402

from opsee.adapters.evidence import GhAttestations, Trivy  # noqa: E402
from opsee.adapters.github import GitHubRuns  # noqa: E402
from opsee.adapters.http import Http  # noqa: E402

CALLER = (ROOT / "repos/opsee-demo-orders/.github/workflows/ci.yml").read_text(encoding="utf-8")
PINNED = re.findall(r"release-build\.yml@([0-9a-f]{40})", CALLER)[0]  # the reviewed commit that both services pin
KINDS = ("https://slsa.dev/provenance/v1", "https://cyclonedx.org/bom", "predicate/test-result/v1", "predicate/scan-result/v1")
COMMANDS = {
    "gh": """#!/usr/bin/env python3
import pathlib, sys
folder, kinds, a = pathlib.Path({folder!r}), {kinds!r}, sys.argv[1:]
service = "payments" if "payments" in a[2] else "orders"
kind = a[8]
assert a == ["attestation", "verify", a[2], "--repo", "Soham-o/opsee-demo-" + service, "--signer-workflow",
             "Soham-o/opsee-workflows/.github/workflows/release-build.yml", "--predicate-type", kind, "--format", "json"], a
print((folder / f"{{service}}-{{next(i for i, k in enumerate(kinds) if kind.endswith(k))}}.json").read_text())
""",
    "trivy": """#!/usr/bin/env python3
import pathlib, sys
folder, a = pathlib.Path({folder!r}), sys.argv[1:]
if "--version" in a:
    print((folder / "version.json").read_text()); sys.exit()
assert a[:-1] == ["image", "--quiet", "--scanners", "vuln", "--format", "json", "--output", a[7], "--exit-code", "0", "--image-src", "remote"], a
service = "payments" if "payments" in a[-1] else "orders"
pathlib.Path(a[7]).write_bytes((folder / (service + ".json")).read_bytes())
""",
}


class SignedIn:
    """Reads public data with the token of the environment instead of an App's."""

    def __init__(self) -> None:
        self.http = Http("https://api.github.com")

    def call(self, method: str, repository: str, path: str, ok: tuple[int, ...] = (200,), **kwargs: Any) -> Any:
        head = {"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json"}
        return self.http.json(method, f"/repos/{repository}{path}", headers=head, ok=ok, **kwargs)


def main() -> None:
    folder = pathlib.Path(sys.argv[1]).resolve()
    digests = {s: json.loads((folder / f"{s}.json").read_text(encoding="utf-8"))["ArtifactName"] for s in ("payments", "orders")}
    conftest.TRUSTED = PINNED
    template = conftest.template.__wrapped__()  # type: ignore[attr-defined]
    with tempfile.TemporaryDirectory() as name, conftest.fresh(template) as rig:
        for command, text in COMMANDS.items():
            file = pathlib.Path(name) / command
            file.write_text(text.format(folder=str(folder), kinds=KINDS), encoding="utf-8")
            file.chmod(0o755)
        reader = GitHubRuns(SignedIn())  # type: ignore[arg-type]
        rig.ctx.github = reader
        rig.ctx.attestations = GhAttestations(command=f"{name}/gh")
        rig.ctx.scanner = Trivy(f"{name}/trivy", cache=name)
        for service, number in (("payments", 1518236724), ("orders", 1518237338)):
            rig.setup(service=service, repo_id=number)
            image, _, digest = digests[service].partition("@")
            repository = f"Soham-o/opsee-demo-{service}"
            statement = json.loads((folder / f"{service}-0.json").read_text(encoding="utf-8"))[0]["verificationResult"]["statement"]
            commit = statement["predicate"]["buildDefinition"]["resolvedDependencies"][0]["digest"]["gitCommit"]
            rig.world.images[f"{image}:sha-{commit}"] = digest
            recent, _ = reader.runs_since(repository, None)
            runs = [r for r in (reader.run(repository, i) for i in recent) if r.head_sha == commit and r.event == "push"]
            with rig.ctx.tx() as conn:
                for run in runs:
                    rig.ctx.queue.enqueue(conn, "ingest_run", key=None, repository_id=run.repository_id, run_id=run.id)
            rig.run()
            release = rig.sql("SELECT r.id, r.status::text AS status, a.digest FROM releases r JOIN artifacts a ON a.id = r.artifact_id"
                              " JOIN services s ON s.id = r.service_id WHERE s.slug = %s", service)[0]  # fmt: skip
            proofs = rig.sql("SELECT kind::text AS kind, status::text AS status FROM evidence e JOIN artifacts a ON a.id = e.artifact_id"
                             " WHERE a.digest = %s ORDER BY kind", digest)  # fmt: skip
            rules = rig.sql("SELECT outcome::text AS outcome, rule_results AS results FROM policy_evaluations WHERE release_id = %s ORDER BY evaluated_at DESC", release["id"])  # fmt: skip
            print(json.dumps({"service": service, "recent_runs": len(recent), "run": dataclasses.asdict(runs[0])["id"], "jobs": len(runs[0].jobs),
                              "release": release["status"], "digest": release["digest"], "evidence": sorted(f"{p['status']} {p['kind']}" for p in proofs),
                              "verdict": rules[0]["outcome"], "rules": [f"{r['result']} {r['rule']}" for r in rules[0]["results"]]}))  # fmt: skip


if __name__ == "__main__":
    main()
