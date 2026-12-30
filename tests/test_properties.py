"""No order of events reaches a commit without what the policy asked for."""

from __future__ import annotations

import pathlib
import re
from typing import Any

import psycopg
import pytest
from conftest import STANDARD, Rig
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from opsee.db import many
from opsee.domain import states

ROOT = pathlib.Path(__file__).parents[1]
STEPS = ("approve_production", "reject_production", "approve_risk", "work", "new_high", "new_critical", "fixed_scan", "cancel", "expire", "refresh", "resume",
         "promote", "break", "repair", "rescue", "lose_job")  # fmt: skip


def do(rig: Rig, step: str, people: dict[str, Any], release: Any) -> None:
    """One event. A refusal is fine: the question is only what can never happen."""
    waiting = rig.sql(
        "SELECT id, status::text AS status FROM deployments WHERE environment_id = environment_id('prod-sim') ORDER BY created_at DESC LIMIT 1"
    )
    scans = {
        "new_high": {"high": 1, "needs_attention": ["HIGH A b"]},
        "new_critical": {"critical": 1, "needs_attention": ["CRITICAL A b"]},
        "fixed_scan": {},
    }
    if step in scans:
        rig.world.scans[release["digest"]] = scans[step]
    elif step in ("approve_production", "reject_production", "approve_risk") and waiting:
        kind = "high_vulnerability_risk" if step == "approve_risk" else "production_promotion"
        found = rig.sql("SELECT q.id, q.policy_evaluation_id FROM approval_requests q WHERE deployment_id = %s AND kind = %s::approval_kind"
                        " ORDER BY requested_at DESC LIMIT 1", waiting[0]["id"], kind)  # fmt: skip
        if found:
            who = people["security" if kind == "high_vulnerability_risk" else "second"]
            who.client.post(f"/api/v1/approvals/{found[0]['id']}/decision", headers={"Idempotency-Key": f"k-{rig._next}-{step}-{len(rig.world.sent)}"},
                            json={"decision": "reject" if "reject" in step else "approve", "reason": "a sufficient reason", "digest": release["digest"],
                                  "policy_evaluation_id": str(found[0]["policy_evaluation_id"])})  # fmt: skip
    elif step == "work":
        rig.run()
    elif step == "rescue":
        rig.job("rescue_stuck", after_seconds=0)
    elif step == "lose_job":
        job = rig.take()
        if job:
            rig.finish(job, "failed")
    elif step == "expire":
        rig.job("expire_approvals")
    elif step in ("break", "repair"):
        rig.world.unhealthy = {release["digest"]} if step == "break" else set()
    elif step == "cancel" and waiting:
        people["first"].client.post(
            f"/api/v1/deployments/{waiting[0]['id']}/cancel",
            json={"reason": "a sufficient reason"},
            headers={"Idempotency-Key": f"c-{waiting[0]['id']}"},
        )
    elif step in ("refresh", "resume", "promote"):
        path, body = {
            "refresh": ("evidence/refresh", None),
            "resume": ("resume", {"reason": "a sufficient reason"}),
            "promote": ("deployments", {"environment": "prod-sim"}),
        }[step]
        rig._next += 1
        people["first"].client.post(
            f"/api/v1/releases/{release['id']}/{path}", json=body, headers={"Idempotency-Key": f"step-{rig._next}"}
        )


def check(rig: Rig) -> None:
    """What must be true after every step, read directly from the database."""
    with rig.ctx.tx() as conn:
        for row in many(conn, "SELECT d.id, d.artifact_id, d.gitops_commit, v.outcome::text, v.rule_results, d.policy_evaluation_id FROM deployments d"
                        " JOIN policy_evaluations v ON v.id = d.policy_evaluation_id WHERE d.environment_id = environment_id('prod-sim') AND d.kind = 'promote'"
                        " AND d.status IN ('queued','committing','syncing','verifying','succeeded','failed')"):  # fmt: skip
            given_ = {r["kind"]: r["status"] for r in many(conn, "SELECT kind::text, status::text FROM approval_requests WHERE policy_evaluation_id = %s",
                                                            row["policy_evaluation_id"])}  # fmt: skip
            assert given_.get("production_promotion") == "approved"
            assert set(given_.values()) == {"approved"}
            if any(r["rule"] == "high_vulnerabilities" and r["result"] == "require_approval" for r in row["rule_results"]):
                assert "high_vulnerability_risk" in given_
            assert row["outcome"] == "require_approval"
        assert not many(conn, "SELECT 1 FROM deployments WHERE status = ANY('{committing,syncing,verifying,succeeded}') GROUP BY service_id, environment_id"
                        " HAVING count(*) FILTER (WHERE status <> 'succeeded') > 1")  # fmt: skip
        assert not many(conn, "SELECT * FROM audit_verify()")
    ids = [re.search(r"Opsee-Deployment-Id: (\S+)", c["message"]) for c in rig.world.commits]
    assert len({m[1] for m in ids if m}) == len(rig.world.commits)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.sampled_from(STEPS), min_size=1, max_size=14), st.sampled_from(["clean", "high"]))
def test_no_sequence_of_events_gets_past_the_approvals(template: str, steps: list[str], start: str) -> None:
    from conftest import fresh

    with fresh(template) as rig:
        rig.setup(STANDARD)
        people = {
            "first": rig.person("a", "release_manager"),
            "second": rig.person("b", "release_manager"),
            "security": rig.person("s", "security_approver"),
        }
        release = rig.release(scan={"high": 1, "needs_attention": ["HIGH A b"]} if start == "high" else None)
        for environment in ("dev", "staging"):
            assert rig.promote(people["first"], release, environment)["status"] == "succeeded"
        rig.promote(people["first"], release, "prod-sim")
        for step in steps:
            do(rig, step, people, release)
            check(rig)
        rig.run()
        check(rig)


def test_both_state_machines_equal_the_tables_in_the_database(rig: Rig) -> None:
    for name, machine in (("release", states.RELEASE), ("deployment", states.DEPLOYMENT)):
        rows = rig.sql(f"SELECT from_status::text AS a, to_status::text AS b FROM {name}_transitions")
        assert {(r["a"], r["b"]) for r in rows} == {(a, b) for a, targets in machine.items() for b in targets}
        members = rig.sql(
            "SELECT enumlabel AS x FROM pg_enum JOIN pg_type t ON t.oid = enumtypid WHERE typname = %s", f"{name}_status"
        )
        assert {r["x"] for r in members} == set(machine)
        assert {b for targets in machine.values() for b in targets} <= set(machine)


def test_every_transition_is_checked() -> None:
    for machine, check_ in ((states.RELEASE, states.check_release), (states.DEPLOYMENT, states.check_deployment)):
        for current, targets in machine.items():
            for wanted in machine:
                if wanted in targets:
                    check_(current, wanted)
                else:
                    with pytest.raises(states.IllegalTransition):
                        check_(current, wanted)


def test_the_first_migration_is_the_documented_schema() -> None:
    blocks = re.findall(r"```sql\n(.*?)```", (ROOT / "docs/DATABASE_DESIGN.md").read_text(encoding="utf-8"), re.S)
    documented = max(blocks, key=len) if len(blocks) == 1 or len(max(blocks, key=len)) > 20_000 else "".join(blocks)
    migration = (ROOT / "src/opsee/migrations/0001_reference_schema.sql").read_text(encoding="utf-8")

    def squeeze(text: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", text)).strip()

    assert squeeze(documented) == squeeze(migration)


def test_a_changed_audit_row_is_found(rig: Rig) -> None:
    """AC-11."""
    rig.setup()
    rig.release()
    boss = rig.person("boss", admin=True)
    with rig.owner() as conn:
        conn.execute("ALTER TABLE audit_events DISABLE TRIGGER USER")
        conn.execute("UPDATE audit_events SET actor_id = 'somebody' WHERE seq = 4")
    answer = boss.get("/audit-events/verify")
    assert (answer["intact"], answer["broken_seq"]) == (False, 4)


def test_the_application_role_cannot_rewrite_history(rig: Rig) -> None:
    rig.setup()
    rig.release()
    for statement in ("UPDATE audit_events SET actor_id = 'x'", "DELETE FROM audit_events", "TRUNCATE audit_events", "DELETE FROM releases",
                      "UPDATE evidence SET status = 'verified'", "ALTER TABLE audit_events DISABLE TRIGGER USER", "UPDATE policy_versions SET version = 2",
                      "DELETE FROM approval_decisions", "INSERT INTO release_transitions VALUES ('blocked','released')"):  # fmt: skip
        with pytest.raises(psycopg.Error), rig.ctx.tx() as conn:
            conn.execute(statement.encode())
