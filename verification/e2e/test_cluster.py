"""The acceptance criteria on a real cluster. The tests build on each other and run in order."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import time
import urllib.error
import urllib.request

import pytest
from stack import PORTS, ROOT, TOOLS, Stack, kubectl, run, wait

BROKEN_IN_PRODUCTION = (
    'while read l; do case "$l" in *prod-sim.svc*) export FAULT_MODE=errors;; esac; done </etc/resolv.conf; exec python -m orders'
)
MEMORY: dict[str, str] = {}


def ask(port: int, path: str, body: dict[str, object] | None = None) -> tuple[int, dict[str, object]]:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", None if body is None else json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Idempotency-Key": f"e2e-{time.time_ns()}"})  # fmt: skip
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


@pytest.mark.parametrize("service", ["payments", "orders"])
def test_ac_1_a_healthy_change_reaches_production_after_one_approval(stack: Stack, service: str) -> None:
    digest = stack.build(service)
    release = stack.release(digest, "eligible", "promoting")
    waiting = stack.to_production(release)
    stack.deployed(release, "prod-sim", "succeeded")
    assert stack.running(service, "prod-sim") == {digest}
    assert waiting["artifact_id"] == release["artifact_id"]
    assert stack.release(digest, "released")
    MEMORY[service] = digest


def test_the_two_services_work_together_through_the_network_rules(stack: Stack) -> None:
    order = {
        "customer_ref": "SYNTHETIC-CUSTOMER-0001",
        "currency": "EUR",
        "lines": [{"sku": "DEMO-MUG", "quantity": 2, "unit_price_minor": 499}],
    }
    status, answer = ask(PORTS["orders"]["prod-sim"], "/orders", order)
    assert (status, answer["status"]) == (201, "confirmed"), answer


def test_the_network_refuses_everything_else(stack: Stack) -> None:
    probe = "import socket,sys\ns=socket.socket(); s.settimeout(4)\ntry:\n s.connect((sys.argv[1],int(sys.argv[2]))); print('open')\nexcept OSError as e: print('closed')"

    def reach(environment: str, service: str, host: str, port: str) -> str:
        return kubectl("exec", "-n", environment, f"deploy/{service}", "--", "python", "-c", probe, host, port)

    payments = {e: kubectl("get", "svc", "payments", "-n", e, "-o", "jsonpath={.spec.clusterIP}") for e in ("dev", "prod-sim")}
    assert reach("dev", "orders", payments["dev"], "80") == "open"
    assert reach("dev", "orders", payments["prod-sim"], "80") == "closed"
    assert (
        reach("dev", "payments", kubectl("get", "svc", "orders", "-n", "dev", "-o", "jsonpath={.spec.clusterIP}"), "80") == "closed"
    )
    assert (
        reach("dev", "orders", kubectl("get", "svc", "kubernetes", "-n", "default", "-o", "jsonpath={.spec.clusterIP}"), "443")
        == "closed"
    )


@pytest.mark.parametrize(
    ("image", "extra", "reason"),
    [("ghcr.io/soham-o/opsee-demo-orders:latest", "", "named by digest"), ("docker.io/library/busybox@sha256:" + "a" * 64, "", "named by digest"),
     ("ghcr.io/soham-o/opsee-demo-orders@sha256:" + "a" * 64, "hostNetwork: true", "PodSecurity")],
)  # fmt: skip
def test_the_cluster_itself_refuses_unknown_images_and_privileges(stack: Stack, image: str, extra: str, reason: str) -> None:
    safe = "securityContext: {allowPrivilegeEscalation: false, runAsNonRoot: true, capabilities: {drop: [ALL]}, seccompProfile: {type: RuntimeDefault}}"
    limits = "resources: {requests: {cpu: 1m, memory: 1Mi}, limits: {memory: 8Mi}}"
    spec = f"""{{{extra + "," if extra else ""} containers: [{{name: a, image: "{image}", {safe}, {limits}}}]}}"""
    pod = f"{{apiVersion: v1, kind: Pod, metadata: {{name: intruder, namespace: dev}}, spec: {spec}}}"
    with pytest.raises(RuntimeError, match=reason):
        kubectl("apply", "-f", "-", stdin=pod)


def test_ac_2_a_critical_vulnerability_never_gets_near_the_cluster(stack: Stack) -> None:
    digest = stack.build("orders", counts={"critical": 1})
    release = stack.release(digest, "blocked")
    assert stack.sql("SELECT id FROM deployments WHERE release_id = %s", release["id"]) == []


@pytest.mark.parametrize(
    "certificate",
    [{"buildSignerURI": "https://github.com/Soham-o/opsee-demo-orders/.github/workflows/ci.yml@refs/heads/main"}, {"sourceRepositoryURI": "https://github.com/someone/else"},
     {"buildSignerDigest": "b" * 40}],
)  # fmt: skip
def test_ac_8_evidence_of_somebody_else_is_invalid(stack: Stack, certificate: dict[str, str]) -> None:
    release = stack.release(stack.build("orders", certificate=certificate), "blocked")
    kinds = stack.sql(
        "SELECT DISTINCT status::text AS s FROM evidence WHERE artifact_id = %s AND verified_by = 'gh-attestation'",
        release["artifact_id"],
    )
    assert kinds == [{"s": "invalid"}]


def test_ac_10_a_change_by_hand_is_noticed(stack: Stack) -> None:
    before = stack.git("show", "main:apps/payments-staging.yaml")
    old = MEMORY["payments"]
    clone = stack.folder / "intruder"
    run("git", "clone", "-q", str(stack.folder / "Soham-o/opsee-gitops.git"), str(clone))
    file = clone / "apps/payments-staging.yaml"
    file.write_text(before.replace(old, stack.image("payments")) + "\n", encoding="utf-8")
    identity = ("-c", "user.name=somebody", "-c", "user.email=none")
    run("git", "-C", str(clone), *identity, "commit", "-qam", "Quick fix")
    run("git", "-C", str(clone), "push", "-q")

    def noticed() -> object:
        stack.job("reconcile_gitops")
        time.sleep(2)
        return stack.sql("SELECT id FROM incidents WHERE kind = 'unmanaged_change' AND resolved_at IS NULL")

    found = wait("the incident", noticed, 90)
    run("git", "-C", str(clone), *identity, "revert", "--no-edit", "HEAD")
    run("git", "-C", str(clone), "push", "-q")
    stack.people["mia"].post(f"/incidents/{found[0]['id']}/resolve", {"resolution": "The change was undone in Git"})
    wait("the old version", lambda: stack.running("payments", "staging") == {old})


def test_ac_9_a_worker_killed_during_the_commit_makes_one_commit(stack: Stack) -> None:
    (stack.folder / "slow-answer").write_text("6", encoding="utf-8")
    digest = stack.build("orders")
    release = stack.release(digest, "promoting")
    wait("the commit", lambda: digest in stack.git("show", "main:apps/orders-dev.yaml"), 60)
    stack.stop("worker", signal.SIGKILL)
    (stack.folder / "slow-answer").unlink()
    assert stack.deployed(release, "dev", "committing")["gitops_commit"] is None
    started = time.monotonic()
    stack.start_worker()
    done = stack.deployed(release, "dev", "succeeded", "failed", seconds=400)
    print(f"recovered after {time.monotonic() - started:.0f} s")
    assert done["status"] == "succeeded"
    commits = stack.git("log", "--format=%B", "main", "--", "apps/orders-dev.yaml")
    assert commits.count(f"Opsee-Deployment-Id: {done['id']}") == 1
    MEMORY["orders-dev"] = digest


def test_ac_6_errors_after_the_deployment_bring_the_old_version_back(stack: Stack) -> None:
    digest = stack.build("orders", ENTRY=BROKEN_IN_PRODUCTION)
    release = stack.release(digest, "promoting")
    stack.to_production(release)
    failed = stack.deployed(release, "prod-sim", "failed", seconds=200)
    assert failed["failure_reason"] == "failed checks: metric"
    wait("the old version", lambda: stack.running("orders", "prod-sim") == {MEMORY["orders"]}, 120)
    back = wait(
        "the rollback",
        lambda: stack.sql("SELECT id FROM deployments WHERE rollback_of_id = %s AND status = 'succeeded'", failed["id"]),
        120,
    )
    assert back
    assert stack.release(digest, "halted")
    incident = stack.sql(
        "SELECT kind, extract(epoch FROM resolved_at - opened_at) AS seconds FROM incidents WHERE deployment_id = %s", failed["id"]
    )
    assert [i["kind"] for i in incident] == ["verification_failed"]
    print(f"recovery took {incident[0]['seconds']:.0f} s")
    observed = stack.sql("SELECT observed FROM health_checks WHERE deployment_id = %s AND NOT passed", failed["id"])[0]["observed"]
    assert observed["error_rate"] > 0.02


def test_a_version_that_keeps_crashing_is_taken_back(stack: Stack) -> None:
    """The same script as in the live runbook. The image is fine; its pods are deleted again and again."""
    digest = stack.build("orders")
    release = stack.release(digest, "promoting")
    env = {**os.environ, "KUBECTL": str(TOOLS / "kubectl"), "HEALTHY_SECONDS": "4", "WAIT_SECONDS": "300"}
    script = subprocess.Popen([str(ROOT / "tools/crash_new_version.sh"), "orders", "prod-sim"], env=env)
    stack.to_production(release)
    failed = stack.deployed(release, "prod-sim", "failed", seconds=200)
    assert "http" in failed["failure_reason"]
    assert script.wait(200) == 0
    wait("the old version", lambda: stack.running("orders", "prod-sim") == {MEMORY["orders"]}, 60)
    text = "SELECT id FROM deployments WHERE rollback_of_id = %s AND status = 'succeeded'"
    assert wait("the rollback", lambda: stack.sql(text, failed["id"]), 120)


def test_ac_3_and_12_two_approvals_and_a_late_finding(stack: Stack) -> None:
    digest = stack.build("payments", counts={"high": 1})
    release = stack.release(digest, "promoting")
    stack.deployed(release, "dev", "succeeded")
    stack.promote(release, "staging")
    stack.deployed(release, "staging", "succeeded")
    stack.promote(release, "prod-sim")
    waiting = stack.deployed(release, "prod-sim", "awaiting_approval")
    stack.decide("ravi", waiting, kind="high_vulnerability_risk")
    stack.judge(digest, high=2)  # something new becomes known before the second approval
    stack.decide("mia", waiting)

    def again() -> bool:
        return (
            len(stack.sql("SELECT id FROM approval_requests WHERE deployment_id = %s AND status = 'pending'", waiting["id"])) == 2
        )

    wait("new approval requests", again, 60)
    assert stack.running("payments", "prod-sim") == {MEMORY["payments"]}
    stack.decide("ravi", waiting, "reject", kind="high_vulnerability_risk")
    assert stack.deployed(release, "prod-sim", "rejected")
    assert stack.running("payments", "prod-sim") == {MEMORY["payments"]}


def test_ac_13_no_way_back_to_a_version_with_a_critical_finding(stack: Stack) -> None:
    digest = stack.build("orders", ENTRY=BROKEN_IN_PRODUCTION)
    release = stack.release(digest, "promoting")
    waiting = stack.to_production(release)
    stack.judge(MEMORY["orders"], critical=1)
    failed = stack.deployed(release, "prod-sim", "failed", seconds=200)
    incident = wait(
        "the incident",
        lambda: stack.sql("SELECT * FROM incidents WHERE deployment_id = %s AND kind = 'rollback_blocked'", failed["id"]),
    )[0]
    assert (incident["severity"], incident["reason_code"]) == ("critical", "critical_vulnerability")
    last = stack.git("log", "-1", "--format=%B", "main", "--", "apps/orders-prod-sim.yaml")
    assert re.search(r"Opsee-Deployment-Id: (\S+)", last)[1] == str(waiting["id"])  # type: ignore[index]
    assert stack.running("orders", "prod-sim") == {digest}
    mia = stack.people["mia"]
    mia.post(f"/incidents/{incident['id']}/resolve", {"resolution": "let us forget about it"}, (409,))
    mia.post(
        f"/incidents/{incident['id']}/recovery-decisions", {"decision": "fix_forward", "reason": "A corrected build is on its way"}
    )

    fixed = stack.build("orders")
    stack.to_production(stack.release(fixed, "promoting"))
    stack.release(fixed, "released", seconds=120)
    assert stack.running("orders", "prod-sim") == {fixed}
    mia.post(f"/incidents/{incident['id']}/resolve", {"resolution": "The corrected build is in production"})
    MEMORY["orders"] = fixed


def test_ac_5_a_change_made_while_opsee_was_off_is_found(stack: Stack) -> None:
    """No webhook and no help: only the schedule of the reconciler. The target is five minutes."""
    stack.stop("api")
    stack.stop("worker")
    digest = stack.build("payments")
    stack.start_api()
    stack.start_worker()
    started = time.monotonic()
    wait(
        "the release",
        lambda: stack.sql("SELECT r.id FROM releases r JOIN artifacts a ON a.id = r.artifact_id WHERE a.digest = %s", digest),
        300,
    )
    print(f"found after {time.monotonic() - started:.0f} s")
    assert stack.deployed(stack.release(digest, "promoting"), "dev", "succeeded")


def test_the_whole_story_can_be_checked_afterwards(stack: Stack) -> None:
    root = stack.people["root"]
    assert root.get("/audit-events/verify")["intact"] is True
    for release in root.get("/releases?limit=200")["items"]:
        export = root.get(f"/releases/{release['id']}/export")
        assert all(export["replayed_verdicts"].values())
    commits = stack.git("log", "--format=%an %B%x00", "main").split("\0")
    made = [c for c in commits if "Opsee-Deployment-Id" in c]
    recorded = stack.sql("SELECT count(*) AS n FROM deployments WHERE gitops_commit IS NOT NULL")[0]["n"]
    assert len(made) == recorded
    # Every commit names the audit entry that was newest then, so the trail cannot be replaced as a whole without changing Git.
    heads = {h for c in made for h in re.findall(r"Opsee-Audit-Head: (\w+)", c)}
    known = {r["hash"] for r in stack.sql("SELECT hash FROM audit_events")}
    assert heads <= known
    print(json.dumps(root.get("/reports/delivery")))
