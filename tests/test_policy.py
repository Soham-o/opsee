import copy
import datetime as dt
from typing import Any

import pytest
from conftest import STANDARD
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from opsee.domain.policy import Evidence, Facts, Gate, Policy, evaluate

NOW = dt.datetime(2026, 12, 30, 12, tzinfo=dt.UTC)


def policy(**changes: Any) -> Policy:
    document = copy.deepcopy(STANDARD)
    document["release_policy"].update(changes)
    return Policy.model_validate(document)


def proof(kind: str, status: str = "verified", age: float = 1, **summary: Any) -> Evidence:
    return Evidence(kind, status, NOW - dt.timedelta(hours=age), summary)


def facts(production: bool = False, **changes: Any) -> Facts:
    scan = {"critical": 0, "high": 0, "unknown": 0, "needs_attention": [], **changes.pop("scan", {})}
    evidence = {
        "provenance": proof("provenance"), "test_report": proof("test_report"), "sbom": proof("sbom"),
        "secret_scan": proof("secret_scan", count=0), "config_scan": proof("config_scan", high=0),
        "vulnerability_scan": proof("vulnerability_scan", age=changes.pop("age", 1), **scan),
    }  # fmt: skip
    for name, value in changes.pop("replace", {}).items():
        if value is None:
            evidence.pop(name)
        else:
            evidence[name] = value
    return Facts(evidence, is_production=production, **{"previous_verified": True, "target_succeeded": True, **changes})


def rule(verdict: Any, name: str) -> str:
    return str(next(r.result for r in verdict.rules if r.rule == name))


def test_clean_release() -> None:
    assert evaluate(policy(), "eligibility", facts(), NOW).outcome == "allow"
    assert evaluate(policy(), "deploy", facts(), NOW).outcome == "allow"
    production = evaluate(policy(), "deploy", facts(True), NOW)
    assert (production.outcome, production.approvals) == ("require_approval", ("production_promotion",))
    assert evaluate(policy(), "rollback", facts(), NOW).outcome == "allow"


@pytest.mark.parametrize(
    "found", [{"scan": {"high": 1}}, {"scan": {"unknown": 2}}, {"replace": {"config_scan": proof("c", high=1)}}]
)
def test_risk_needs_a_second_approval_in_production_and_is_recorded_elsewhere(found: dict[str, Any]) -> None:
    production = evaluate(policy(), "deploy", facts(True, **copy.deepcopy(found)), NOW)
    assert production.approvals == ("high_vulnerability_risk", "production_promotion")
    gates: tuple[Gate, ...] = ("eligibility", "deploy")
    for gate in gates:
        verdict = evaluate(policy(), gate, facts(**copy.deepcopy(found)), NOW)
        assert verdict.outcome == "allow" and "warn" in {r.result for r in verdict.rules}


@pytest.mark.parametrize("gate", ["eligibility", "deploy"])
@pytest.mark.parametrize(
    ("change", "name"),
    [
        ({"scan": {"critical": 1}}, "critical_vulnerabilities"),
        ({"replace": {"secret_scan": proof("s", count=1)}}, "secrets_found"),
        ({"age": 25}, "scan_age"),
        ({"age": -1}, "scan_age"),
        ({"replace": {"provenance": None}}, "provenance_required"),
        ({"replace": {"provenance": proof("p", "invalid", error="wrong signer")}}, "provenance_required"),
        ({"replace": {"test_report": None}}, "tests_required"),
        ({"replace": {"sbom": None}}, "sbom_required"),
        ({"replace": {"secret_scan": None}}, "secrets_found"),
        ({"replace": {"config_scan": proof("c", "invalid", high=0)}}, "config_scan_high"),
        ({"replace": {"vulnerability_scan": None}}, "critical_vulnerabilities"),
        ({"scan": {"critical": "0"}}, "critical_vulnerabilities"),
        ({"scan": {"critical": -1}}, "critical_vulnerabilities"),
        ({"scan": {"critical": True}}, "critical_vulnerabilities"),
        ({"replace": {"vulnerability_scan": proof("v", high=0, unknown=0)}}, "critical_vulnerabilities"),
    ],
)
def test_refusals_hold_in_every_environment(gate: Gate, change: dict[str, Any], name: str) -> None:
    verdict = evaluate(policy(), gate, facts(True, **copy.deepcopy(change)), NOW)
    assert verdict.outcome == "deny" and rule(verdict, name) == "deny" and verdict.approvals == ()
    assert verdict.reasons("deny")


def test_promotion_order() -> None:
    late = facts(previous_environment="staging", previous_verified=False)
    assert rule(evaluate(policy(), "deploy", late, NOW), "previous_environment") == "deny"
    ready = facts(previous_environment="staging")
    assert evaluate(policy(), "deploy", ready, NOW).outcome == "allow"


def test_rollback_gate() -> None:
    for change, name in (({"scan": {"critical": 1}}, "critical_vulnerabilities"), ({"age": 30}, "scan_age"),
                         ({"target_succeeded": False}, "rollback_target"), ({"replace": {"vulnerability_scan": None}}, "scan_age")):  # fmt: skip
        verdict = evaluate(policy(), "rollback", facts(True, **copy.deepcopy(change)), NOW)
        assert verdict.outcome == "deny" and rule(verdict, name) == "deny"
    risky = evaluate(policy(high_vulnerabilities="block"), "rollback", facts(True, scan={"high": 3, "unknown": 1}), NOW)
    assert risky.outcome == "allow" and rule(risky, "high_vulnerabilities") == "warn"
    missing = evaluate(policy(), "rollback", facts(replace={"test_report": None}), NOW)
    assert missing.outcome == "allow", "a rollback target was tested when it was released"


def test_actions() -> None:
    assert evaluate(policy(high_vulnerabilities="block"), "deploy", facts(scan={"high": 1}), NOW).outcome == "deny"
    allowed = evaluate(policy(high_vulnerabilities="allow"), "deploy", facts(True, scan={"high": 1}), NOW)
    assert allowed.approvals == ("production_promotion",)
    assert evaluate(policy(sbom_required=False), "deploy", facts(replace={"sbom": None}), NOW).outcome == "allow"
    invalid = evaluate(policy(sbom_required=False), "deploy", facts(replace={"sbom": proof("s", "invalid")}), NOW)
    assert rule(invalid, "sbom_required") == "warn"


def test_fingerprint_follows_what_an_approver_reads() -> None:
    base = evaluate(policy(), "deploy", facts(True, scan={"high": 1, "needs_attention": ["CVE-1"]}), NOW).fingerprint
    same = evaluate(policy(), "deploy", facts(True, age=2, scan={"high": 1, "needs_attention": ["CVE-1"]}), NOW).fingerprint
    swapped = evaluate(policy(), "deploy", facts(True, scan={"high": 1, "needs_attention": ["CVE-2"]}), NOW).fingerprint
    assert base == same != swapped


@pytest.mark.parametrize(
    "change",
    [{"critical_vulnerabilities": "allow"}, {"critical_vulnerabilities": "approval_required"}, {"unknown_vulnerabilities": "allow"},
     {"rollback_critical_vulnerabilities": "allow"}, {"production_approval": "optional"}, {"tests_required": False},
     {"provenance_required": False}, {"allow_self_approval": True}, {"criticl_vulnerabilities": "block"},
     {"max_scan_age_hours": 0}, {"max_scan_age_hours": 10_000}, {"sbom_required": "yes"}],
)  # fmt: skip
def test_a_softer_or_mistyped_policy_cannot_be_published(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        policy(**change)


def test_demonstration_policy() -> None:
    document: dict[str, Any] = copy.deepcopy(STANDARD) | {"demonstration": True}
    document["release_policy"]["allow_self_approval"] = True
    assert Policy.model_validate(document).release_policy.allow_self_approval


counts = st.one_of(st.integers(0, 3), st.none(), st.text(max_size=2), st.booleans(), st.integers(-3, -1))


@given(critical=counts, high=counts, unknown=counts, secrets=counts, config=counts, age=st.floats(-2, 60),
       status=st.sampled_from(["verified", "invalid", ""]), production=st.booleans(), previous=st.booleans(),
       gate=st.sampled_from(["eligibility", "deploy", "rollback"]))  # fmt: skip
def test_no_input_reaches_production_without_approval_or_passes_with_a_critical_finding(
    critical: Any, high: Any, unknown: Any, secrets: Any, config: Any, age: float, status: str,
    production: bool, previous: bool, gate: Any,
) -> None:  # fmt: skip
    given_facts = facts(
        production, age=age, scan={"critical": critical, "high": high, "unknown": unknown},
        previous_environment="staging", previous_verified=previous,
        replace={"secret_scan": proof("s", status, count=secrets), "config_scan": proof("c", status, high=config)},
    )  # fmt: skip
    verdict = evaluate(policy(), gate, given_facts, NOW)
    if verdict.outcome != "deny":
        assert critical == 0 and type(critical) is int and age <= 24
        if gate != "rollback":
            assert secrets == 0 and status == "verified"
        if gate == "deploy":
            assert previous
            assert production == (verdict.outcome == "require_approval") == ("production_promotion" in verdict.approvals)
    assert evaluate(policy(), gate, given_facts, NOW) == verdict, "same input, same verdict"
