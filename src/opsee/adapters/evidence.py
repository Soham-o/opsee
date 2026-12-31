"""Signed evidence through GitHub's CLI, and our own scan through Trivy. Both run without a shell."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from collections.abc import Sequence
from typing import Any

from opsee.db import Row
from opsee.errors import TemporaryFailure
from opsee.ports import Proof

MAX_REPORT = 100 * 1024 * 1024  # a usual report is 1 to 5 MB
ISSUER = "https://token.actions.githubusercontent.com"
GITHUB = "https://github.com/"
PROVENANCE = "https://slsa.dev/provenance/v1"
SBOM = "https://cyclonedx.org/bom"
PREDICATES = {"provenance": PROVENANCE, "sbom": SBOM, "test_report": "test-result/v1", "scan": "scan-result/v1"}


def _run(command: Sequence[str], timeout: int, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise TemporaryFailure(f"{command[0]} did not finish: {type(error).__name__}") from error


def identity_problems(entry: Any, service: Row, artifact: Row, trusted: Sequence[str], predicate_type: str) -> list[str]:
    """`gh` has checked the signature. This checks whose signature it is, against our own records."""
    try:
        result = entry["verificationResult"]
        cert, statement = result["signature"]["certificate"], result["statement"]
        subjects = {s["digest"].get("sha256") for s in statement["subject"]}
    except (KeyError, TypeError, AttributeError):
        return ["unreadable attestation"]
    checks = {
        "wrong issuer": cert.get("issuer") == ISSUER,
        "wrong signer workflow": str(cert.get("buildSignerURI", "")).partition("@")[0] == GITHUB + service["trusted_workflow"],
        "unreviewed workflow commit": cert.get("buildSignerDigest") in trusted,
        "unregistered source repository": cert.get("sourceRepositoryURI") == GITHUB + service["repo_full_name"]
        and str(cert.get("sourceRepositoryIdentifier")) == str(service["github_repo_id"]),
        "wrong source commit": cert.get("sourceRepositoryDigest") == artifact["source_sha"],
        "wrong branch": cert.get("sourceRepositoryRef") == f"refs/heads/{service['release_branch']}",
        "not a GitHub-hosted runner": cert.get("runnerEnvironment") == "github-hosted",
        "wrong image digest": subjects == {artifact["digest"].removeprefix("sha256:")},
        "wrong kind of statement": statement.get("predicateType") == predicate_type,
    }
    return [reason for reason, ok in checks.items() if not ok]


def _count(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("not a count")
    return value


def facts_from(kind: str, predicate: Any, service: Row, artifact: Row, signer: str) -> list[tuple[str, dict[str, Any]]]:
    """Turn a signed statement into the few facts the policy engine reads."""
    if kind == "provenance":
        return [("provenance", {"source_sha": artifact["source_sha"], "signer_commit": signer})]
    if kind == "sbom":
        if not predicate["components"]:
            raise ValueError("empty SBOM")
        return [("sbom", {"components": len(predicate["components"])})]
    if kind == "test_report":
        source = {"repository": service["repo_full_name"], "commit": artifact["source_sha"]}
        if predicate["result"] != "PASSED" or predicate["source"] != source:
            raise ValueError("the tests did not pass for this commit")
        return [("test_report", {"tests": _count(predicate["tests"]), "skipped": _count(predicate["skipped"])})]
    return [
        ("secret_scan", {"count": _count(predicate["secrets"])}),
        ("config_scan", {"high": len(predicate["config_high"]), "rules": list(predicate["config_high"])[:50]}),
    ]


class GhAttestations:
    def __init__(self, token: Any = None, command: str = "gh") -> None:
        self._token, self._command = token, command

    def _fetch(self, service: Row, artifact: Row, predicate_type: str) -> list[Any]:
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", "/nonexistent"),
            "GH_PROMPT_DISABLED": "1",
            "GH_NO_UPDATE_NOTIFIER": "1",
        }
        if self._token:
            env["GH_TOKEN"] = self._token(service["repo_full_name"])
        # A reusable workflow signs with its own identity. gh must be told which one, or it refuses genuine evidence.
        run = _run([self._command, "attestation", "verify", f"oci://{artifact['image_repository']}@{artifact['digest']}", "--repo",
                    service["repo_full_name"], "--signer-workflow", service["trusted_workflow"],
                    "--predicate-type", predicate_type, "--format", "json"], 120, env)  # fmt: skip
        if run.returncode == 0:
            found = json.loads(run.stdout)
            if isinstance(found, list) and found:
                return found
            raise TemporaryFailure("gh reported success without an attestation")
        if re.search(r"no attestations found|HTTP 404|no matching predicate", run.stderr, re.I):
            return []
        raise TemporaryFailure(f"gh could not check the evidence: {run.stderr.strip()[-200:]}")

    def verify(self, service: Row, artifact: Row, trusted_commits: Sequence[str]) -> list[Proof]:
        base = f"{GITHUB}{service['trusted_workflow'].split('/.github/')[0]}/predicate/"
        proofs = []
        for kind, name in PREDICATES.items():
            predicate_type = name if name.startswith("https://") else base + name
            proofs += self._judge(
                kind, predicate_type, self._fetch(service, artifact, predicate_type), service, artifact, trusted_commits
            )
        return proofs

    def _judge(
        self, kind: str, predicate_type: str, entries: list[Any], service: Row, artifact: Row, trusted: Sequence[str]
    ) -> list[Proof]:
        """One attestation without a single problem is enough. Problems are never averaged over several."""
        targets = ("secret_scan", "config_scan") if kind == "scan" else (kind,)
        best: list[str] = []
        for entry in entries:
            problems = identity_problems(entry, service, artifact, trusted, predicate_type)
            if not problems:
                try:
                    facts = facts_from(
                        kind,
                        entry["verificationResult"]["statement"].get("predicate"),
                        service,
                        artifact,
                        entry["verificationResult"]["signature"]["certificate"]["buildSignerDigest"],
                    )
                    return [self._proof(k, "verified", summary, entry) for k, summary in facts]
                except (KeyError, TypeError, ValueError) as error:
                    problems = [str(error) if isinstance(error, ValueError) else "unreadable statement"]
            best = problems if not best or len(problems) < len(best) else best
        if not entries:
            return []  # nothing to store; the policy engine reports it as missing
        return [self._proof(k, "invalid", {"error": ", ".join(best)}, entries[0]) for k in targets]

    @staticmethod
    def _proof(kind: str, status: str, summary: dict[str, Any], entry: Any) -> Proof:
        return Proof(kind, status, summary, json.dumps(entry, sort_keys=True).encode(), "gh-attestation", "gh")


def summarise(report: Any) -> dict[str, Any]:
    """Counts per severity, once for each advisory and package. An unfamiliar level is an error."""
    if report.get("SchemaVersion") != 2 or not any(r.get("Class") in ("os-pkgs", "lang-pkgs") for r in report.get("Results") or []):
        raise TemporaryFailure("the scanner found no packages")
    seen = {(v["VulnerabilityID"], v["PkgName"]): v for r in report["Results"] for v in r.get("Vulnerabilities") or []}
    counts = dict.fromkeys(("critical", "high", "medium", "low", "unknown"), 0)
    for item in seen.values():
        level = str(item.get("Severity", "")).lower()
        if level not in counts:
            raise TemporaryFailure(f"unfamiliar severity {level!r}")
        counts[level] += 1
    serious = [v for v in seen.values() if v["Severity"] in ("CRITICAL", "HIGH", "UNKNOWN")]
    return {**counts, "fixable_high": sum(1 for v in serious if v["Severity"] == "HIGH" and v.get("FixedVersion")),
            "needs_attention": sorted({f"{v['Severity']} {v['VulnerabilityID']} {v['PkgName']}" for v in serious})}  # fmt: skip


class Trivy:
    """Scans the image by digest. The scanner gets no credential: the images are public."""

    def __init__(self, command: str = "trivy", cache: str = "/var/cache/trivy", timeout: int = 300) -> None:
        self._command, self._cache, self._timeout = command, cache, timeout

    def scan(self, image: str, digest: str) -> Proof:
        env = {"PATH": os.environ.get("PATH", ""), "TRIVY_CACHE_DIR": self._cache, "HOME": self._cache}
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "report.json")
            run = _run([self._command, "image", "--quiet", "--scanners", "vuln", "--format", "json", "--output", target, "--exit-code", "0",
                        "--image-src", "remote", f"{image}@{digest}"], self._timeout, env)  # fmt: skip
            if run.returncode != 0:
                raise TemporaryFailure(f"trivy failed: {run.stderr.strip()[-200:]}")
            if os.path.getsize(target) > MAX_REPORT:
                raise TemporaryFailure("the scan report is unreasonably large")
            with open(target, "rb") as file:
                raw = file.read()
        report = json.loads(raw)
        if report.get("ArtifactName") != f"{image}@{digest}":
            raise TemporaryFailure("trivy scanned something else")
        version = _run([self._command, "--version", "--format", "json"], 30, env)
        info = json.loads(version.stdout) if version.returncode == 0 else {}
        updated = (info.get("VulnerabilityDB") or {}).get("UpdatedAt")
        return Proof(
            "vulnerability_scan", "verified", summarise(report), raw, "opsee-trivy", str(info.get("Version", "unknown")), updated
        )
