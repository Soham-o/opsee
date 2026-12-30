"""From a build to production, through the real API, queue and database."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import DEMONSTRATION, STANDARD, Rig


def test_a_healthy_change_reaches_production_after_one_approval(rig: Rig) -> None:
    """AC-1, with stand-ins for GitHub and the cluster."""
    rig.setup()
    manager, developer = rig.person("mia", "release_manager"), rig.person("dev", "developer")
    release = rig.release()
    assert release["status"] == "eligible"

    for environment in ("dev", "staging"):
        assert rig.promote(developer, release, environment)["status"] == "succeeded"
    waiting = rig.promote(manager, release, "prod-sim")
    assert waiting["status"] == "awaiting_approval"
    # The person who asked for the deployment may not approve it.
    rig.approve(manager, waiting, 403)
    second = rig.person("ravi", "release_manager")
    assert rig.approve(second, waiting)["separation_of_duties"] is True
    rig.run()

    assert rig.deployment(waiting["id"])["status"] == "succeeded"
    assert rig.status(release) == "released"
    assert rig.world.files["apps/orders-prod-sim.yaml"] == release["digest"]
    assert len(rig.world.commits) == 3
    assert developer.get("/audit-events/verify")["intact"] is True
    export = developer.get(f"/releases/{release['id']}/export")
    assert all(export["replayed_verdicts"].values())
    assert {e["type"] for e in rig.world.sent} == {"deployment.succeeded", "approval.requested", "approval.decided"}


def test_self_approval_is_refused_then_labelled(rig: Rig) -> None:
    """AC-14."""
    rig.setup()
    author = rig.person("soham", "release_manager", "developer", github_id=500)
    release = rig.release(author=500)
    for environment in ("dev", "staging"):
        rig.promote(author, release, environment)
    waiting = rig.promote(author, release, "prod-sim")
    assert rig.approve(author, waiting, 403)["code"] == "self_approval_not_allowed"

    author.post(f"/deployments/{waiting['id']}/cancel", {"reason": "switch to the demonstration policy"})
    rig.setup(DEMONSTRATION)
    waiting = rig.promote(author, release, "prod-sim")
    rig.approve(author, waiting, 403)  # the server was not started for demonstrations
    rig.settings_change(demo_mode=True)
    shown = rig.approve(author, waiting)
    assert (shown["self_approval"], shown["separation_of_duties"], shown["policy"]) == (True, False, "demonstration@1")
    rig.run()
    assert rig.status(release) == "released"
    export = author.get(f"/releases/{release['id']}/export")
    assert "approval.self_approved" in [e["action"] for e in export["timeline"]]
    assert export["release"]["approvals"][0]["separation_of_duties"] is False


def test_a_critical_vulnerability_blocks_the_release(rig: Rig) -> None:
    """AC-2."""
    rig.setup(auto=True)
    release = rig.release(scan={"critical": 1, "needs_attention": ["CRITICAL CVE-1 openssl"]})
    assert release["status"] == "blocked"
    assert rig.sql("SELECT count(*) AS n FROM deployments")[0]["n"] == 0
    rig.person("mia", "release_manager").post(f"/releases/{release['id']}/deployments", {"environment": "dev"}, 409)
    assert [e["type"] for e in rig.world.sent] == ["release.blocked"]
    assert "CVE" not in str(rig.world.sent)


@pytest.mark.parametrize("rejected", ["production_promotion", "high_vulnerability_risk", None])
def test_a_high_vulnerability_needs_two_approvals(rig: Rig, rejected: str | None) -> None:
    """AC-3: either rejection stops it, and only both approvals let it pass."""
    rig.setup()
    manager, second, security = (
        rig.person("a", "release_manager"),
        rig.person("b", "release_manager"),
        rig.person("s", "security_approver"),
    )
    release = rig.release(scan={"high": 1, "needs_attention": ["HIGH CVE-2 zlib"]})
    rig.promote(manager, release, "dev")
    rig.promote(manager, release, "staging")
    waiting = rig.promote(manager, release, "prod-sim")
    rig.approve(security, waiting, 403)  # the wrong role for this kind
    for who, kind in ((security, "high_vulnerability_risk"), (second, "production_promotion")):
        rig.approve(who, waiting, kind=kind, decision="reject" if kind == rejected else "approve")
        rig.run()
        if kind == rejected:
            assert rig.deployment(waiting["id"])["status"] == "rejected"
            assert "apps/orders-prod-sim.yaml" not in rig.world.files
            return
        if who is security:
            assert rig.deployment(waiting["id"])["status"] == "awaiting_approval"
    assert rig.deployment(waiting["id"])["status"] == "succeeded"


def test_a_new_finding_after_the_approval_invalidates_it(rig: Rig) -> None:
    """AC-12."""
    rig.setup()
    manager, second = rig.person("a", "release_manager"), rig.person("b", "release_manager")
    release = rig.release()
    rig.promote(manager, release, "dev")
    rig.promote(manager, release, "staging")
    waiting = rig.promote(manager, release, "prod-sim")
    rig.approve(second, waiting)
    rig.world.scans[release["digest"]] = {"high": 1, "needs_attention": ["HIGH CVE-3 xz"]}
    rig.run()
    assert rig.deployment(waiting["id"])["status"] == "awaiting_approval"
    found = {(r["kind"], r["status"]) for r in rig.sql("SELECT kind::text, status::text FROM approval_requests")}
    assert found == {
        ("production_promotion", "invalidated"),
        ("production_promotion", "pending"),
        ("high_vulnerability_risk", "pending"),
    }
    # And a critical one refuses the deployment and the release.
    rig.approve(second, waiting)
    rig.approve(rig.person("s", "security_approver"), waiting, kind="high_vulnerability_risk")
    rig.world.scans[release["digest"]] = {"critical": 1, "needs_attention": ["CRITICAL CVE-4 xz"]}
    rig.run()
    assert rig.deployment(waiting["id"])["status"] == "rejected"
    assert rig.status(release) == "blocked"
    assert "apps/orders-prod-sim.yaml" not in rig.world.files


def test_an_approval_expires(rig: Rig) -> None:
    rig.setup({**STANDARD, "release_policy": {**STANDARD["release_policy"], "approval_ttl_hours": 1}})
    manager, second = rig.person("a", "release_manager"), rig.person("b", "release_manager")
    release = rig.release()
    rig.promote(manager, release, "dev")
    rig.promote(manager, release, "staging")
    waiting = rig.promote(manager, release, "prod-sim")
    with rig.owner() as conn:  # move the request into the past; the application cannot do this
        conn.execute("ALTER TABLE approval_requests DISABLE TRIGGER USER")
        conn.execute(
            "UPDATE approval_requests SET requested_at = now() - interval '2 hours', expires_at = now() - interval '1 hour'"
        )
        conn.execute("ALTER TABLE approval_requests ENABLE TRIGGER USER")
    rig.approve(second, waiting, 409)
    assert rig.job("expire_approvals") == 1
    assert rig.deployment(waiting["id"])["status"] == "expired"


def test_promotion_keeps_its_order_and_one_deployment_at_a_time(rig: Rig) -> None:
    rig.setup()
    manager = rig.person("a", "release_manager")
    release = rig.release()
    manager.post(f"/releases/{release['id']}/deployments", {"environment": "staging"}, 422)
    manager.post(f"/releases/{release['id']}/deployments", {"environment": "nowhere"}, 422)
    first = manager.post(f"/releases/{release['id']}/deployments", {"environment": "dev"}, 202)
    assert manager.post(f"/releases/{release['id']}/deployments", {"environment": "dev"}, 409)["code"] == "deployment_in_progress"
    manager.post(f"/deployments/{first['id']}/cancel", {"reason": "not needed any more"})
    rig.run()
    assert rig.deployment(first["id"])["status"] == "cancelled"
    assert rig.world.commits == []


# --- Failure and rollback ---------------------------------------------------------------------------


def two_releases(rig: Rig) -> tuple[Any, Any, Any]:
    rig.setup()
    manager, second = rig.person("a", "release_manager"), rig.person("b", "release_manager")
    good = rig.release()
    for environment in ("dev", "staging"):
        rig.promote(manager, good, environment)
    waiting = rig.promote(manager, good, "prod-sim")
    rig.approve(second, waiting)
    rig.run()
    assert rig.status(good) == "released"
    bad = rig.release()
    for environment in ("dev", "staging"):
        rig.promote(manager, bad, environment)
    waiting = rig.promote(manager, bad, "prod-sim")
    assert (
        second.get(f"/approvals/{rig.sql('SELECT id FROM approval_requests ORDER BY requested_at DESC')[0]['id']}")[
            "rollback_target"
        ]["digest"]
        == good["digest"]
    )
    rig.approve(second, waiting)
    return good, bad, waiting


def test_a_failed_deployment_returns_to_the_approved_target(rig: Rig) -> None:
    """AC-6."""
    good, bad, waiting = two_releases(rig)
    rig.world.unhealthy.add(bad["digest"])
    rig.run()
    assert rig.deployment(waiting["id"])["status"] == "failed"
    assert rig.world.files["apps/orders-prod-sim.yaml"] == good["digest"]
    assert (rig.status(bad), rig.status(good)) == ("halted", "released")
    incident = rig.sql("SELECT *, resolved_at - opened_at AS recovery FROM incidents")
    assert len(incident) == 1
    assert incident[0]["kind"] == "verification_failed"
    assert incident[0]["recovery"].total_seconds() > 0
    viewer = rig.person("v", "viewer")
    report = viewer.get("/reports/delivery")
    assert (report["production_deployments"], report["failed_changes"], report["recoveries"]) == (2, 1, 1)
    assert "Roll back orders release 1" in rig.world.commits[-1]["message"]


def test_no_rollback_to_a_version_with_a_critical_vulnerability(rig: Rig) -> None:
    """AC-13."""
    good, bad, waiting = two_releases(rig)
    rig.world.unhealthy.add(bad["digest"])
    rig.world.scans[good["digest"]] = {"critical": 1, "needs_attention": ["CRITICAL CVE-9 openssl"]}
    before = len(rig.world.commits)
    rig.run()
    assert len(rig.world.commits) == before + 1  # only the failed deployment itself
    incident = rig.sql("SELECT * FROM incidents WHERE kind = 'rollback_blocked'")[0]
    assert (incident["severity"], incident["reason_code"]) == ("critical", "critical_vulnerability")

    manager, developer = rig.person("m", "release_manager"), rig.person("d", "developer")
    path = f"/incidents/{incident['id']}"
    assert manager.post(f"{path}/resolve", {"resolution": "looks fine to me"}, 409)["code"] == "recovery_decision_required"
    developer.post(f"{path}/recovery-decisions", {"decision": "fix_forward", "reason": "fix is in review"}, 403)
    manager.post(f"{path}/recovery-decisions", {"decision": "hold", "reason": "waiting for the security team"}, 201)
    manager.post(f"{path}/resolve", {"resolution": "looks fine to me"}, 409)
    target = rig.sql(
        "SELECT id FROM deployments WHERE artifact_id = %s AND environment_id = environment_id('prod-sim') AND status = 'succeeded'",
        good["artifact_id"],
    )[0]
    manager.post(
        f"{path}/recovery-decisions",
        {"decision": "older_safe_version", "reason": "go back to release 1", "target_deployment_id": str(target["id"])},
        409,
    )
    assert (
        manager.post(f"/deployments/{waiting['id']}/rollback", {"reason": "please go back anyway"}, 409)["code"]
        == "rollback_blocked"
    )
    manager.post(f"{path}/recovery-decisions", {"decision": "fix_forward", "reason": "the fix is in review"}, 201)
    manager.post(f"{path}/resolve", {"resolution": "release 3 fixes it"}, 200)


def test_no_rollback_without_a_current_scan(rig: Rig) -> None:
    good, bad, _ = two_releases(rig)
    rig.world.unhealthy.add(bad["digest"])
    while rig.sql("SELECT count(*) AS n FROM deployments WHERE status = 'failed'")[0]["n"] == 0:
        job = rig.take()
        assert job
        rig.job(job["task_name"], **job["args"])
        rig.finish(job)
    rig.world.down.add("scanner")
    with rig.owner() as conn:
        conn.execute("ALTER TABLE evidence DISABLE TRIGGER USER")
        conn.execute("UPDATE evidence SET collected_at = collected_at - interval '3 days' WHERE kind = 'vulnerability_scan'")
        conn.execute("ALTER TABLE evidence ENABLE TRIGGER USER")
    rig.run()
    assert rig.sql("SELECT reason_code FROM incidents WHERE kind = 'rollback_blocked'")[0]["reason_code"] == "scan_unavailable"
    assert rig.world.files["apps/orders-prod-sim.yaml"] == bad["digest"]
    assert rig.status(good) == "released"


def test_the_first_deployment_has_nothing_to_return_to(rig: Rig) -> None:
    rig.setup()
    manager = rig.person("a", "release_manager")
    release = rig.release()
    rig.world.unhealthy.add(release["digest"])
    assert rig.promote(manager, release, "dev")["status"] == "failed"
    assert rig.sql("SELECT reason_code FROM incidents WHERE kind = 'rollback_blocked'")[0]["reason_code"] == "no_known_good"
    assert rig.status(release) == "halted"
    rig.world.unhealthy.clear()
    manager.post(f"/releases/{release['id']}/resume", {"reason": "the test cluster was broken"})
    assert rig.promote(manager, release, "dev")["status"] == "succeeded"


def test_a_failed_rollback_stops_and_calls_for_help(rig: Rig) -> None:
    good, bad, _ = two_releases(rig)
    rig.world.unhealthy |= {bad["digest"], good["digest"]}
    before = len(rig.world.commits)
    rig.run()
    assert len(rig.world.commits) == before + 2
    assert [r["kind"] for r in rig.sql("SELECT kind FROM incidents ORDER BY opened_at")] == [
        "verification_failed",
        "rollback_failed",
    ]


def test_a_person_can_roll_back_a_healthy_deployment(rig: Rig) -> None:
    good, bad, waiting = two_releases(rig)
    rig.run()
    assert (rig.status(bad), rig.status(good)) == ("released", "superseded")
    manager, developer = rig.person("m", "release_manager"), rig.person("d", "developer")
    options = developer.get(f"/deployments/{waiting['id']}/rollback-candidates")["items"]
    assert [(o["release_number"], o["outcome"]) for o in options] == [(1, "allow")]
    developer.post(f"/deployments/{waiting['id']}/rollback", {"reason": "customers see wrong totals"}, 403)
    manager.post(f"/deployments/{waiting['id']}/rollback", {"reason": "customers see wrong totals"}, 202)
    rig.run()
    assert (rig.status(bad), rig.status(good)) == ("rolled_back", "released")
    assert rig.world.files["apps/orders-prod-sim.yaml"] == good["digest"]


def test_a_sync_that_never_ends_fails(rig: Rig) -> None:
    rig.setup()
    rig.settings_change(sync_timeout_seconds=1)
    rig.world.not_syncing = True
    release = rig.release()
    made = rig.person("a", "release_manager").post(f"/releases/{release['id']}/deployments", {"environment": "dev"}, 202)
    for _ in range(3):
        job = rig.take()
        assert job
        rig.job(job["task_name"], **job["args"])
        rig.finish(job)
    assert rig.deployment(made["id"])["status"] == "syncing"
    with rig.owner() as conn:
        conn.execute("UPDATE deployments SET sync_deadline = now() - interval '1 second'")
    rig.run()
    assert rig.deployment(made["id"])["status"] == "failed"


def test_argocd_being_down_never_counts_as_healthy(rig: Rig) -> None:
    rig.setup()
    release = rig.release()
    rig.world.down.add("argocd")
    made = rig.person("a", "release_manager").post(f"/releases/{release['id']}/deployments", {"environment": "dev"}, 202)
    for _ in range(6):
        job = rig.take()
        assert job
        rig.job(job["task_name"], **job["args"])
        rig.finish(job)
    assert rig.deployment(made["id"])["status"] == "syncing"
    rig.world.down.clear()
    rig.run()
    assert rig.deployment(made["id"])["status"] == "succeeded"


def test_drift_opens_one_incident(rig: Rig) -> None:
    """AC-10."""
    rig.setup()
    release = rig.release()
    rig.promote(rig.person("a", "release_manager"), release, "dev")
    with rig.owner() as conn:
        conn.execute("UPDATE deployments SET started_at = now() - interval '5 minutes'")
    assert rig.job("reconcile_gitops") == 0
    rig.world.files["apps/orders-dev.yaml"] = "sha256:" + "e" * 64
    assert (rig.job("reconcile_gitops"), rig.job("reconcile_gitops")) == (1, 0)
    assert rig.sql("SELECT kind FROM incidents")[0]["kind"] == "unmanaged_change"


def test_the_approver_sees_what_really_runs(rig: Rig) -> None:
    """A failed version that could not be rolled back is still the running one."""
    good, bad, _ = two_releases(rig)
    rig.world.unhealthy.add(bad["digest"])
    rig.world.scans[good["digest"]] = {"critical": 1}
    rig.run()
    manager = rig.person("m", "release_manager")
    third = rig.release()
    for environment in ("dev", "staging", "prod-sim"):
        rig.promote(manager, third, environment)
    pending = manager.get("/approvals?status=pending")["items"][0]
    running = manager.get(f"/approvals/{pending['id']}")["currently_running"]
    assert (running["number"], running["status"]) == (2, "failed")


def step(rig: Rig, times: int) -> None:
    for _ in range(times):
        job = rig.take()
        assert job
        rig.job(job["task_name"], **job["args"])
        rig.finish(job)


def test_a_prometheus_outage_never_passes_a_deployment(rig: Rig) -> None:
    rig.setup()
    release = rig.release()
    rig.world.down.add("prometheus")
    made = rig.person("a", "release_manager").post(f"/releases/{release['id']}/deployments", {"environment": "dev"}, 202)
    step(rig, 12)
    assert rig.deployment(made["id"])["status"] == "verifying"
    with rig.owner() as conn:
        conn.execute("UPDATE deployments SET sync_deadline = now() - interval '1 second'")
    rig.run()
    assert rig.deployment(made["id"])["status"] == "failed"


def test_a_clear_failure_does_not_wait_for_prometheus(rig: Rig) -> None:
    rig.setup()
    release = rig.release()
    rig.world.down.add("prometheus")
    rig.world.unhealthy.add(release["digest"])
    assert rig.promote(rig.person("a", "release_manager"), release, "dev")["failure_reason"] == "failed checks: http"


def test_errors_in_live_traffic_fail_a_deployment(rig: Rig) -> None:
    rig.setup()
    release = rig.release()
    rig.world.erroring.add(release["digest"])
    assert rig.promote(rig.person("a", "release_manager"), release, "dev")["failure_reason"] == "failed checks: metric"
