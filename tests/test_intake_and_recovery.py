"""Webhooks, reconciliation, repeated work and killed workers."""

from __future__ import annotations

import concurrent.futures
import dataclasses
import hashlib
import hmac
import json
import uuid
from typing import Any

import pytest
from conftest import DEPLOYER_KEY, READER_KEY, Rig
from fastapi.testclient import TestClient

from opsee.errors import RateLimited, TemporaryFailure
from opsee.ports import Job


def deliver(
    rig: Rig,
    body: Any,
    *,
    event: str = "workflow_run",
    key: str = READER_KEY,
    delivery: str | None = None,
    signature: str | None = None,
) -> Any:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    signed = signature if signature is not None else "sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()
    client = TestClient(rig.app, base_url="http://opsee.test", raise_server_exceptions=False)
    return client.post("/api/v1/webhooks/github", content=raw, headers={"X-Hub-Signature-256": signed, "X-GitHub-Event": event,
                       "X-GitHub-Delivery": delivery or str(uuid.uuid4())})  # fmt: skip


def hint(run_id: int, repository: int = 77) -> dict[str, Any]:
    return {"action": "completed", "repository": {"id": repository}, "workflow_run": {"id": run_id, "conclusion": "success"}}


def test_ten_identical_webhooks_at_once_make_one_release(rig: Rig) -> None:
    """AC-4."""
    rig.setup()
    run, _ = rig.build()
    delivery = str(uuid.uuid4())
    with concurrent.futures.ThreadPoolExecutor(10) as pool:
        answers = list(pool.map(lambda _: deliver(rig, hint(run.id), delivery=delivery), range(10)))
    assert {a.status_code for a in answers} == {202}
    assert sorted(a.json()["status"] for a in answers) == ["accepted"] + ["duplicate"] * 9
    rig.run()
    assert rig.sql("SELECT count(*) AS n FROM webhook_deliveries")[0]["n"] == 1
    assert rig.sql("SELECT count(*) AS n FROM releases")[0]["n"] == 1


def test_the_same_run_handled_by_many_workers_makes_one_release(rig: Rig) -> None:
    rig.setup()
    run, _ = rig.build()
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: rig.job("ingest_run", repository_id=77, run_id=run.id), range(8)))
    assert sorted(results) == ["release created"] + ["release exists"] * 7


def test_a_release_appears_without_any_webhook(rig: Rig) -> None:
    """AC-5."""
    rig.setup()
    rig.build()
    assert rig.job("reconcile_github") == 1
    rig.run()
    assert rig.sql("SELECT status::text FROM releases") == [{"status": "eligible"}]
    assert rig.job("reconcile_github") == 0


@pytest.mark.parametrize(
    ("body", "options", "status"),
    [
        (hint(1), {"signature": ""}, 401),
        (hint(1), {"signature": "sha256=" + "0" * 64}, 401),
        (hint(1), {"key": "another-value"}, 401),
        (b"x" * (1024 * 1024 + 1), {}, 413),
        (b"[]", {}, 422),
        (b"not json", {}, 422),
        (hint(1), {"delivery": "not-a-uuid"}, 422),
        ({"zen": "hi", "repository": {"id": 77}}, {"event": "ping"}, 202),
        (hint(1), {"event": "issues"}, 202),
        ({"ref": "refs/heads/main", "repository": {"id": 9}}, {"event": "push", "key": DEPLOYER_KEY}, 202),
    ],
)
def test_webhook_answers(rig: Rig, body: Any, options: dict[str, Any], status: int) -> None:
    assert deliver(rig, body, **options).status_code == status
    assert rig.sql("SELECT count(*) AS n FROM webhook_deliveries")[0]["n"] == (1 if status == 202 else 0)


@pytest.mark.parametrize(
    ("change", "result"),
    [
        ({"event": "pull_request", "pull_request": 4}, "recorded"),
        ({"head_branch": "feature"}, "recorded"),
        ({"called_workflows": ()}, "recorded"),
        ({"called_workflows": (("someone/else/.github/workflows/release-build.yml", "a" * 40),)}, "recorded"),
        ({"conclusion": "failure"}, "recorded"),
        ({"status": "in_progress", "conclusion": None}, "recorded"),
        ({"repository_id": 78}, "GitHub answered with a different run"),
    ],
)
def test_only_a_trusted_build_on_the_release_branch_makes_a_release(rig: Rig, change: dict[str, Any], result: str) -> None:
    rig.setup()
    run, _ = rig.build(**change)
    assert rig.job("ingest_run", repository_id=77, run_id=run.id) == result
    assert rig.sql("SELECT count(*) AS n FROM releases")[0]["n"] == 0


def test_unknown_repositories_and_missing_images(rig: Rig) -> None:
    rig.setup()
    run, _ = rig.build()
    assert rig.job("ingest_run", repository_id=5, run_id=run.id) == "repository is not registered"
    rig.world.images.clear()
    assert rig.job("ingest_run", repository_id=77, run_id=run.id) == "the run succeeded but published no image"


def test_a_failed_run_is_explained(rig: Rig) -> None:
    rig.setup()
    jobs = (Job(1, "build / lint", "success"), Job(2, "build / test", "failure", "Run unit tests"))
    run, _ = rig.build(conclusion="failure", jobs=jobs, failed_tests=tuple(f"tests/test_a.py::test_{i}" for i in range(12)))
    rig.job("ingest_run", repository_id=77, run_id=run.id)
    viewer = rig.person("v", "viewer")
    shown = viewer.get("/pipeline-runs")["items"][0]
    assert "“build / test” ended as failure at step “Run unit tests”. Category: tests." in shown["failure_summary"]
    assert shown["failure_summary"].endswith("and 2 more.")
    assert len(viewer.get(f"/pipeline-runs/{shown['id']}")["jobs"]) == 2
    rig.run()
    assert rig.world.sent[0]["type"] == "pipeline.failed"
    assert "test_a.py" not in str(rig.world.sent[0])
    again = dataclasses.replace(run, id=run.id + 5000, jobs=(), conclusion="cancelled")
    rig.world.runs[again.id] = again
    rig.job("ingest_run", repository_id=77, run_id=again.id)


# --- Evidence that cannot be collected --------------------------------------------------------------


def test_an_outage_leads_to_a_retry_and_then_to_a_visible_failure(rig: Rig) -> None:
    rig.setup()
    rig.world.down.add("scanner")
    release = rig.release()
    assert release["status"] == "evidence_failed"
    assert "scanner is down" in release["status_reason"]
    rig.world.down.clear()
    developer, viewer = rig.person("d", "developer"), rig.person("v", "viewer")
    viewer.post(f"/releases/{release['id']}/evidence/refresh", None, 403)
    developer.post(f"/releases/{release['id']}/evidence/refresh", None, 202)
    rig.run()
    assert rig.status(release) == "eligible"


def test_a_rate_limit_is_respected(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.setup()
    run, _ = rig.build()
    rig.job("ingest_run", repository_id=77, run_id=run.id)

    def limited(*_: Any) -> Any:
        raise RateLimited("slow down", 90)

    monkeypatch.setattr(rig.world, "verify", limited)
    job = rig.take()
    assert job
    rig.job(job["task_name"], **job["args"])
    rig.finish(job)
    waiting = rig.sql("SELECT extract(epoch FROM scheduled_at - now())::int AS s FROM procrastinate_jobs WHERE status = 'todo'")
    assert 80 <= waiting[0]["s"] <= 90


# --- Killed workers -----------------------------------------------------------------------------------


def test_a_worker_killed_between_commit_and_record_leaves_one_commit(rig: Rig) -> None:
    """AC-9."""
    rig.setup()
    manager = rig.person("a", "release_manager")
    release = rig.release()
    rig.world.crash_after_commit = True
    made = manager.post(f"/releases/{release['id']}/deployments", {"environment": "dev"}, 202)
    with pytest.raises(KeyboardInterrupt):
        rig.run()
    assert rig.deployment(made["id"])["status"] == "committing"
    assert rig.job("rescue_stuck", after_seconds=0) == 1
    rig.run()
    assert rig.deployment(made["id"])["status"] == "succeeded"
    assert len(rig.world.commits) == 1


def test_a_worker_killed_at_any_step_does_not_change_the_result(rig: Rig) -> None:
    """NFR-1 and NFR-2: every job runs twice, and half of them are killed first."""
    rig.setup(auto=True)
    rig.release()
    bad, digest = rig.build()
    rig.world.unhealthy.add(digest)
    with rig.ctx.tx() as conn:
        rig.ctx.queue.enqueue(conn, "ingest_run", repository_id=77, run_id=bad.id)
    for _ in range(100):
        job = rig.take()
        if job is None and rig.job("rescue_stuck", after_seconds=0) == 0:
            break
        if job is None:
            continue
        rig.job(job["task_name"], **job["args"])
        rig.job(job["task_name"], **job["args"])
        rig.finish(job, "failed")
    counts = rig.sql("SELECT (SELECT count(*) FROM releases) AS releases, (SELECT count(*) FROM deployments) AS deployments,"
                     " (SELECT count(*) FROM deployments WHERE status = 'succeeded') AS good")[0]  # fmt: skip
    assert counts == {"releases": 2, "deployments": 3, "good": 2}  # first, failed second, rollback
    assert len(rig.world.commits) == 3
    assert len({e["id"] for e in rig.world.sent}) == len(rig.world.sent)


def test_two_workers_on_one_deployment_make_one_commit(rig: Rig) -> None:
    rig.setup()
    manager = rig.person("a", "release_manager")
    release = rig.release()
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(lambda _: manager.client.post(f"/api/v1/releases/{release['id']}/deployments", json={"environment": "dev"},
                                                             headers={"Idempotency-Key": str(uuid.uuid4())}).status_code, range(6)))  # fmt: skip
    assert sorted(codes) == [202, 409, 409, 409, 409, 409]
    rig.run()
    assert len(rig.world.commits) == 1


# --- Messages --------------------------------------------------------------------------------------------


def test_messages_are_retried_and_then_given_up_visibly(rig: Rig) -> None:
    rig.setup()
    rig.world.down.add("n8n")
    rig.release(scan={"critical": 1})
    assert rig.world.sent == []
    row = rig.sql("SELECT attempts, gave_up_at IS NOT NULL AS over, last_error FROM notifications")[0]
    assert (row["attempts"], row["over"], row["last_error"]) == (3, True, "n8n is down")
    assert rig.sql("SELECT count(*) AS n FROM audit_events WHERE action = 'notification.gave_up'")[0]["n"] == 1


def test_an_error_in_a_job_is_counted_and_raised(rig: Rig) -> None:
    with pytest.raises(LookupError):
        rig.job("collect_evidence", release_id=str(uuid.uuid4()))
    with pytest.raises(TemporaryFailure):
        rig.world.down.add("github")
        rig.setup()
        rig.job("reconcile_github")


def test_daily_rescan_and_housekeeping(rig: Rig) -> None:
    rig.setup()
    release = rig.release()
    rig.promote(rig.person("a", "release_manager"), release, "dev")
    before = rig.world.scan_calls
    assert rig.job("rescan_live") == 1
    assert rig.world.scan_calls == before + 1
    rig.world.down.add("scanner")
    assert rig.job("rescan_live") == 0
    rig.job("refresh_gauges")
    deliver(rig, hint(1))
    with rig.owner() as conn:
        conn.execute("UPDATE webhook_deliveries SET received_at = now() - interval '31 days'")
    rig.job("clean_up")
    assert rig.sql("SELECT payload FROM webhook_deliveries")[0]["payload"] is None


def test_work_of_a_dead_worker_is_found_and_work_of_a_living_one_is_left_alone(rig: Rig) -> None:
    rig.setup()
    release = rig.release()
    made = rig.person("a", "release_manager").post(f"/releases/{release['id']}/deployments", {"environment": "dev"}, 202)
    with rig.owner() as conn:
        conn.execute("INSERT INTO procrastinate_workers (last_heartbeat) VALUES (now())")
        conn.execute(
            "UPDATE procrastinate_jobs SET status = 'doing', worker_id = (SELECT max(id) FROM procrastinate_workers) WHERE status = 'todo'"
        )
        assert rig.job("rescue_stuck", after_seconds=0) == 0
        conn.execute("UPDATE procrastinate_workers SET last_heartbeat = now() - interval '5 minutes'")
    assert rig.job("rescue_stuck", after_seconds=0) == 1
    rig.run()
    assert rig.deployment(made["id"])["status"] == "succeeded"
    assert rig.sql("SELECT count(*) AS n FROM procrastinate_jobs WHERE status = 'doing'")[0]["n"] == 0


@pytest.mark.parametrize("lost", ["confirm_deployment", "start_rollback", "deliver_notification"])
def test_every_kind_of_lost_job_is_found(rig: Rig, lost: str) -> None:
    rig.setup()
    manager, second = rig.person("a", "release_manager"), rig.person("b", "release_manager")
    release = rig.release()
    rig.promote(manager, release, "dev")
    if lost == "start_rollback":
        bad, digest = rig.build()
        rig.world.unhealthy.add(digest)
        with rig.ctx.tx() as conn:
            rig.ctx.queue.enqueue(conn, "ingest_run", repository_id=77, run_id=bad.id)
        rig.run()
        target = rig.sql("SELECT r.id FROM releases r JOIN artifacts a ON a.id = r.artifact_id WHERE a.digest = %s", digest)[0]
        manager.post(f"/releases/{target['id']}/deployments", {"environment": "dev"}, 202)
    else:
        rig.promote(manager, release, "staging")
        rig.approve(second, rig.promote(manager, release, "prod-sim"))
    seen = 0
    while job := rig.take():
        if job["task_name"] == lost and not seen:
            seen = 1  # the worker dies before it does anything
        else:
            rig.job(job["task_name"], **job["args"])
            rig.finish(job)
    assert seen
    assert rig.job("rescue_stuck", after_seconds=0) >= 1
    rig.run()
    if lost == "start_rollback":
        assert rig.world.files["apps/orders-dev.yaml"] == release["digest"]
    else:
        assert rig.status(release) == "released"
        assert not rig.sql("SELECT id FROM notifications WHERE delivered_at IS NULL")
