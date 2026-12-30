"""The policy engine: policy + facts + time -> verdict.

A pure function. It does no input or output, reads no clock, and never sees text written by AI.
Missing, invalid or unreadable facts always count against the release.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
from collections.abc import Callable, Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ENGINE_VERSION = "1.0.0"

Outcome = Literal["allow", "require_approval", "deny"]
Result = Literal["pass", "warn", "require_approval", "deny"]
Gate = Literal["eligibility", "deploy", "rollback"]
ApprovalKind = Literal["production_promotion", "high_vulnerability_risk"]
Action = Literal["block", "approval_required", "allow"]


class ReleasePolicy(BaseModel):
    """Unknown keys are refused, so a typing mistake cannot silently switch a rule off."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    tests_required: Literal[True]
    provenance_required: Literal[True]
    sbom_required: bool
    secrets_found: Action = "block"  # leaving it out can only be stricter
    critical_vulnerabilities: Literal["block"]
    high_vulnerabilities: Action
    unknown_vulnerabilities: Literal["block", "approval_required"]
    config_scan_high: Action
    max_scan_age_hours: int = Field(ge=1, le=168)
    rollback_critical_vulnerabilities: Literal["block"]
    staging_health_check: Literal["required"]
    production_approval: Literal["required"]
    allow_self_approval: bool
    approval_ttl_hours: int = Field(ge=1, le=168)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    apiVersion: Literal["opsee/v1"]
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,62}$")
    demonstration: bool = False
    release_policy: ReleasePolicy

    @model_validator(mode="after")
    def self_approval_only_in_demonstrations(self) -> Policy:
        if self.release_policy.allow_self_approval and not self.demonstration:
            raise ValueError("allow_self_approval needs a policy marked demonstration: true")
        return self


def content_hash(document: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclasses.dataclass(frozen=True)
class Evidence:
    """The newest evidence of one kind. `summary` holds normalised facts, never free text."""

    id: str
    status: str
    collected_at: dt.datetime
    summary: Mapping[str, Any]


@dataclasses.dataclass(frozen=True)
class Facts:
    evidence: Mapping[str, Evidence]
    is_production: bool = False
    previous_environment: str | None = None
    previous_verified: bool = False  # the same digest succeeded in the previous environment
    target_succeeded: bool = False  # rollback only: same service and environment


@dataclasses.dataclass(frozen=True)
class RuleResult:
    rule: str
    result: Result
    reason: str
    evidence_id: str | None = None


@dataclasses.dataclass(frozen=True)
class Verdict:
    outcome: Outcome
    rules: tuple[RuleResult, ...]
    approvals: tuple[ApprovalKind, ...]
    fingerprint: str  # changes when what an approver would have to know changes

    def reasons(self, *results: Result) -> str:
        return "; ".join(r.reason for r in self.rules if r.result in results)


Rule = Callable[[ReleasePolicy, Facts, dt.datetime], RuleResult]


def _verified(facts: Facts, kind: str) -> Evidence | None:
    item = facts.evidence.get(kind)
    return item if item is not None and item.status == "verified" else None


def _present(rule: str, kind: str, label: str, required: bool, facts: Facts) -> RuleResult:
    item = facts.evidence.get(kind)
    if item is None:
        return RuleResult(rule, "deny" if required else "warn", f"{label} is missing")
    if item.status != "verified":
        why = str(item.summary.get("error", "verification failed"))
        return RuleResult(rule, "deny" if required else "warn", f"{label} is invalid: {why}", item.id)
    return RuleResult(rule, "pass", f"{label} is verified", item.id)


def _count(item: Evidence, key: str) -> int:
    """A missing, negative or non-numeric count is an error, which the engine turns into a refusal."""
    value = item.summary[key]
    if type(value) is not int or value < 0:
        raise ValueError(f"{key} is not a count")
    return value


def _plural(label: str, count: int) -> str:
    return (
        label
        if count > 1
        else label.replace("vulnerabilities", "vulnerability").replace("secrets", "secret").replace("findings", "finding")
    )


def _limited(rule: str, kind: str, key: str, label: str, action: str, facts: Facts) -> RuleResult:
    item = _verified(facts, kind)
    if item is None:
        return RuleResult(rule, "deny", f"no verified {kind.replace('_', ' ')}")
    found = _count(item, key)
    if found == 0:
        return RuleResult(rule, "pass", f"no {label}", item.id)
    result: Result = {"block": "deny", "approval_required": "require_approval", "allow": "warn"}[action]  # type: ignore[assignment]
    return RuleResult(rule, result, f"{found} {_plural(label, found)}", item.id)


def _scan_age(policy: ReleasePolicy, facts: Facts, now: dt.datetime) -> RuleResult:
    item = _verified(facts, "vulnerability_scan")
    if item is None:
        return RuleResult("scan_age", "deny", "no verified vulnerability scan")
    age = now - item.collected_at
    if age > dt.timedelta(hours=policy.max_scan_age_hours) or age < dt.timedelta(minutes=-5):
        return RuleResult("scan_age", "deny", f"the scan is not from the last {policy.max_scan_age_hours} hours", item.id)
    return RuleResult("scan_age", "pass", f"the scan is from the last {policy.max_scan_age_hours} hours", item.id)


def _previous(policy: ReleasePolicy, facts: Facts, now: dt.datetime) -> RuleResult:
    if facts.previous_environment is None:
        return RuleResult("previous_environment", "pass", "this is the first environment")
    ok = facts.previous_verified
    text = "succeeded" if ok else "has not succeeded"
    return RuleResult("previous_environment", "pass" if ok else "deny", f"this digest {text} in {facts.previous_environment}")


_ARTIFACT_RULES: tuple[tuple[str, Rule], ...] = (
    ("provenance_required", lambda p, f, n: _present("provenance_required", "provenance", "build provenance", True, f)),
    ("tests_required", lambda p, f, n: _present("tests_required", "test_report", "the test result", True, f)),
    ("sbom_required", lambda p, f, n: _present("sbom_required", "sbom", "the SBOM", p.sbom_required, f)),
    (
        "secrets_found",
        lambda p, f, n: _limited("secrets_found", "secret_scan", "count", "secrets found", p.secrets_found, f),
    ),
    (
        "critical_vulnerabilities",
        lambda p, f, n: _limited(
            "critical_vulnerabilities", "vulnerability_scan", "critical", "critical vulnerabilities", "block", f
        ),
    ),
    (
        "high_vulnerabilities",
        lambda p, f, n: _limited(
            "high_vulnerabilities", "vulnerability_scan", "high", "high vulnerabilities", p.high_vulnerabilities, f
        ),
    ),
    (
        "unknown_vulnerabilities",
        lambda p, f, n: _limited(
            "unknown_vulnerabilities",
            "vulnerability_scan",
            "unknown",
            "unrated vulnerabilities",
            p.unknown_vulnerabilities,
            f,
        ),
    ),
    (
        "config_scan_high",
        lambda p, f, n: _limited("config_scan_high", "config_scan", "high", "high configuration findings", p.config_scan_high, f),
    ),
    ("scan_age", _scan_age),
)


def _target(policy: ReleasePolicy, facts: Facts, now: dt.datetime) -> RuleResult:
    ok = facts.target_succeeded
    text = "succeeded here before" if ok else "never succeeded in this environment"
    return RuleResult("rollback_target", "pass" if ok else "deny", f"the target {text}")


def _warn_only(rule: Rule) -> Rule:
    """The target was accepted before, so findings that would need an approval are only recorded."""

    def wrapped(policy: ReleasePolicy, facts: Facts, now: dt.datetime) -> RuleResult:
        found = rule(policy, facts, now)
        return dataclasses.replace(found, result="warn") if found.result == "require_approval" else found

    return wrapped


_BY_NAME = dict(_ARTIFACT_RULES)
_ROLLBACK_RULES: tuple[tuple[str, Rule], ...] = (
    ("rollback_target", _target),
    ("scan_age", _scan_age),
    ("critical_vulnerabilities", _BY_NAME["critical_vulnerabilities"]),
    ("high_vulnerabilities", _warn_only(lambda p, f, n: _limited(
        "high_vulnerabilities", "vulnerability_scan", "high", "high vulnerabilities", "approval_required", f))),
    ("unknown_vulnerabilities", _warn_only(lambda p, f, n: _limited(
        "unknown_vulnerabilities", "vulnerability_scan", "unknown", "unrated vulnerabilities", "approval_required", f))),
)  # fmt: skip


def _run(name: str, rule: Rule, policy: ReleasePolicy, facts: Facts, now: dt.datetime) -> RuleResult:
    try:
        return rule(policy, facts, now)
    except Exception as error:  # an error inside a rule is a refusal, never a pass
        return RuleResult(name, "deny", f"the rule could not be evaluated ({type(error).__name__})")


def _fingerprint(rules: tuple[RuleResult, ...], facts: Facts) -> str:
    scan = facts.evidence.get("vulnerability_scan")
    findings = sorted(str(x) for x in scan.summary.get("needs_attention", [])) if scan else []
    content = [[r.rule, r.result, r.reason] for r in rules if r.rule != "scan_age"]
    return content_hash({"rules": content, "findings": findings})


def evaluate(policy: Policy, gate: Gate, facts: Facts, now: dt.datetime) -> Verdict:
    rules = policy.release_policy
    selected = _ROLLBACK_RULES if gate == "rollback" else _ARTIFACT_RULES
    if gate == "deploy":
        selected = (*selected, ("previous_environment", _previous))
    results = tuple(_run(name, rule, rules, facts, now) for name, rule in selected)

    approvals: list[ApprovalKind] = []
    if gate == "deploy" and facts.is_production:
        if any(r.result == "require_approval" for r in results):
            approvals.append("high_vulnerability_risk")
        results = (
            *results,
            RuleResult("production_approval", "require_approval", "production needs a release manager"),
        )
        approvals.append("production_promotion")
    else:
        # Outside production a finding must not stop the fix from being tested. It is recorded.
        results = tuple(dataclasses.replace(r, result="warn") if r.result == "require_approval" else r for r in results)

    if any(r.result == "deny" for r in results):
        return Verdict("deny", results, (), _fingerprint(results, facts))
    outcome: Outcome = "require_approval" if approvals else "allow"
    return Verdict(outcome, results, tuple(approvals), _fingerprint(results, facts))
