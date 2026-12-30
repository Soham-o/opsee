"""Collect evidence, store it and judge the release. Collecting happens outside transactions."""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
from typing import Any

from psycopg.types.json import Jsonb

from opsee import telemetry
from opsee.core import SYSTEM, Context, audit, lock_release, move_release, notify
from opsee.db import Conn, Row, many, maybe, one
from opsee.domain.policy import ENGINE_VERSION, Evidence, Facts, Gate, Policy, Verdict, evaluate
from opsee.errors import RateLimited, TemporaryFailure
from opsee.ports import Proof

MAX_REPORT = 5 * 1024 * 1024
KINDS = ("test_report", "provenance", "sbom", "vulnerability_scan", "secret_scan", "config_scan")


def store_proof(conn: Conn, artifact_id: Any, proof: Proof, correlation: Any) -> None:
    packed = gzip.compress(proof.report, mtime=0)
    row = one(conn, "INSERT INTO evidence (artifact_id, kind, status, verified_by, tool_version, data_version, summary, report_sha256,"
              " report_gzip) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", artifact_id, proof.kind, proof.status,
              proof.verified_by, proof.tool_version, proof.data_version, Jsonb(proof.summary),
              hashlib.sha256(proof.report).hexdigest(), packed if len(packed) <= MAX_REPORT else None)  # fmt: skip
    audit(conn, SYSTEM, f"evidence.{proof.status}", "artifact", artifact_id, correlation, kind=proof.kind, evidence=row["id"],
          error=proof.summary.get("error"))  # fmt: skip


def latest(conn: Conn, artifact_id: Any) -> dict[str, Evidence]:
    rows = many(conn, "SELECT DISTINCT ON (kind) id, kind::text, status::text, collected_at, summary FROM evidence"
                " WHERE artifact_id = %s ORDER BY kind, collected_at DESC, id", artifact_id)  # fmt: skip
    return {r["kind"]: Evidence(str(r["id"]), r["status"], r["collected_at"], r["summary"]) for r in rows}


def load_policy(conn: Conn, version_id: Any, demo_mode: bool) -> Policy:
    policy = Policy.model_validate(one(conn, "SELECT document FROM policy_versions WHERE id = %s", version_id)["document"])
    if policy.demonstration and not demo_mode:
        # Third of the three conditions: the server must have been started for demonstrations.
        rules = policy.release_policy.model_copy(update={"allow_self_approval": False})
        policy = policy.model_copy(update={"release_policy": rules, "demonstration": False})
    return policy


def judge(
    ctx: Context, conn: Conn, release: Row, policy_version: Any, gate: Gate, facts: Facts, environment: Any = None
) -> tuple[Any, Verdict]:
    """Evaluate and store the verdict together with everything needed to replay it."""
    now = ctx.now()
    policy = load_policy(conn, policy_version, ctx.settings.demo_mode)
    verdict = evaluate(policy, gate, facts, now)
    snapshot = {"evaluated_at": now.isoformat(), "fingerprint": verdict.fingerprint, "approvals": verdict.approvals,
                "facts": {**dataclasses.asdict(facts), "evidence": {k: {"id": e.id, "status": e.status, "summary": dict(e.summary),
                          "collected_at": e.collected_at.isoformat()} for k, e in facts.evidence.items()}}}  # fmt: skip
    row = one(conn, "INSERT INTO policy_evaluations (release_id, gate, environment_id, policy_version_id, engine_version, outcome,"
              " rule_results, input_snapshot) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", release["id"], gate, environment,
              policy_version, ENGINE_VERSION, verdict.outcome, Jsonb([dataclasses.asdict(r) for r in verdict.rules]), Jsonb(snapshot))  # fmt: skip
    place = maybe(conn, "SELECT slug FROM environments WHERE id = %s", environment)
    audit(conn, SYSTEM, f"policy.{verdict.outcome}", "release", release["id"], release["correlation_id"], gate=gate,
          evaluation=row["id"], environment=place and place["slug"], reasons=verdict.reasons("deny", "require_approval"))  # fmt: skip
    telemetry.POLICY.labels(gate, verdict.outcome).inc()
    return row["id"], verdict


def replay(conn: Conn, evaluation_id: Any) -> bool:
    """Would the engine still reach the stored verdict from the stored facts?"""
    import datetime as dt

    row = one(conn, "SELECT e.*, p.document FROM policy_evaluations e JOIN policy_versions p ON p.id = e.policy_version_id"
              " WHERE e.id = %s", evaluation_id)  # fmt: skip
    snapshot = row["input_snapshot"]
    evidence = {k: Evidence(e["id"], e["status"], dt.datetime.fromisoformat(e["collected_at"]), e["summary"])
                for k, e in snapshot["facts"]["evidence"].items()}  # fmt: skip
    facts = Facts(**{**snapshot["facts"], "evidence": evidence})
    verdict = evaluate(
        Policy.model_validate(row["document"]), row["gate"], facts, dt.datetime.fromisoformat(snapshot["evaluated_at"])
    )
    return bool(verdict.outcome == row["outcome"] and verdict.fingerprint == snapshot["fingerprint"])


def collect(ctx: Context, release_id: str) -> str:
    with ctx.tx() as conn:
        release = one(conn, "SELECT * FROM releases WHERE id = %s", release_id)
        if release["status"] != "collecting_evidence":
            return "nothing to do"
        artifact = one(conn, "SELECT * FROM artifacts WHERE id = %s", release["artifact_id"])
        service = one(conn, "SELECT * FROM services WHERE id = %s", release["service_id"])
        commits = [r["commit_sha"] for r in many(conn, "SELECT commit_sha FROM trusted_workflow_versions WHERE workflow_path = %s"
                                                 " AND revoked_at IS NULL", service["trusted_workflow"])]  # fmt: skip
    try:
        proofs = [
            *ctx.attestations.verify(service, artifact, commits),
            ctx.scanner.scan(artifact["image_repository"], artifact["digest"]),
        ]
    except TemporaryFailure as error:
        return _retry_later(ctx, release_id, error)
    with ctx.tx() as conn:
        release = lock_release(conn, release_id)
        if release["status"] != "collecting_evidence":
            return "the release moved on"
        for proof in proofs:
            store_proof(conn, artifact["id"], proof, release["correlation_id"])
        return evaluate_release(ctx, conn, release)


def _retry_later(ctx: Context, release_id: str, error: TemporaryFailure) -> str:
    with ctx.tx() as conn:
        release = lock_release(conn, release_id)
        if release["status"] != "collecting_evidence":
            return "the release moved on"
        tries = release["evidence_retry"] + 1
        conn.execute("UPDATE releases SET evidence_retry = %s WHERE id = %s", (tries, release_id))
        if tries >= ctx.settings.evidence_attempts:
            move_release(conn, release, "evidence_failed", reason=telemetry.redact(str(error))[:300])
            return "gave up for now"
        delay = error.retry_after if isinstance(error, RateLimited) else min(15 * 2**tries, 600)
        ctx.queue.enqueue(conn, "collect_evidence", key=f"evidence:{release_id}:{tries}", delay=delay, release_id=release_id)
        return "will retry"


def evaluate_release(ctx: Context, conn: Conn, release: Row) -> str:
    """The eligibility gate. Uses the policy of the strictest environment, which is production if there is one."""
    target = maybe(conn, "SELECT se.policy_version_id FROM service_environments se JOIN environments e ON e.id = se.environment_id"
                   " WHERE se.service_id = %s ORDER BY e.rank DESC LIMIT 1", release["service_id"])  # fmt: skip
    service = one(conn, "SELECT slug FROM services WHERE id = %s", release["service_id"])["slug"]
    if target is None:
        move_release(conn, release, "evidence_failed", reason="the service has no environment and no policy yet")
        return "no policy"
    _, verdict = judge(ctx, conn, release, target["policy_version_id"], "eligibility", Facts(latest(conn, release["artifact_id"])))
    if verdict.outcome == "deny":
        block(ctx, conn, release, service, verdict)
        return "blocked"
    move_release(conn, release, "eligible")
    first = maybe(conn, "SELECT e.slug FROM service_environments se JOIN environments e ON e.id = se.environment_id"
                  " WHERE se.service_id = %s AND se.auto_promote AND NOT e.is_production AND e.rank = (SELECT min(e2.rank)"
                  " FROM service_environments x JOIN environments e2 ON e2.id = x.environment_id WHERE x.service_id = %s)",
                  release["service_id"], release["service_id"])  # fmt: skip
    if first:
        ctx.queue.enqueue(
            conn,
            "auto_promote",
            key=f"auto:{release['id']}:{first['slug']}",
            release_id=str(release["id"]),
            environment=first["slug"],
        )
    return "eligible"


def block(ctx: Context, conn: Conn, release: Row, service: str, verdict: Verdict) -> None:
    move_release(conn, release, "blocked", reason=verdict.reasons("deny"))
    notify(ctx, conn, "release.blocked", f"release.blocked:{release['id']}:{release['version']}", release["correlation_id"],
           service=service, release_number=release["number"], rules=[r.rule for r in verdict.rules if r.result == "deny"])  # fmt: skip


def rescan(ctx: Context, artifact_id: Any, correlation: Any) -> Proof:
    """A new scan of an artifact. Raises TemporaryFailure when no scan was possible."""
    with ctx.tx() as conn:
        artifact = one(conn, "SELECT * FROM artifacts WHERE id = %s", artifact_id)
    proof = ctx.scanner.scan(artifact["image_repository"], artifact["digest"])
    with ctx.tx() as conn:
        store_proof(conn, artifact_id, proof, correlation)
    return proof


def refresh(ctx: Context, conn: Conn, release: Row, actor: Any) -> None:
    """Collect again. Only a release that is blocked or has failed evidence can go back."""
    move_release(conn, release, "collecting_evidence", actor)
    conn.execute("UPDATE releases SET evidence_retry = 0 WHERE id = %s", (release["id"],))
    ctx.queue.enqueue(conn, "collect_evidence", key=f"evidence:{release['id']}:{release['version']}", release_id=str(release["id"]))
