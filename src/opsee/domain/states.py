"""The two state machines. The database holds the same tables and refuses anything else."""

from __future__ import annotations

RELEASE: dict[str, frozenset[str]] = {
    "collecting_evidence": frozenset({"eligible", "blocked", "evidence_failed", "cancelled"}),
    "evidence_failed": frozenset({"collecting_evidence", "cancelled"}),
    "blocked": frozenset({"collecting_evidence", "cancelled"}),
    "eligible": frozenset({"promoting", "blocked", "superseded", "cancelled"}),
    "promoting": frozenset({"released", "halted", "blocked", "superseded", "cancelled"}),
    "halted": frozenset({"promoting", "superseded", "cancelled"}),
    "released": frozenset({"rolled_back", "superseded"}),
    "rolled_back": frozenset(),
    "superseded": frozenset({"released"}),
    "cancelled": frozenset(),
}

DEPLOYMENT: dict[str, frozenset[str]] = {
    "pending_policy": frozenset({"awaiting_approval", "queued", "rejected", "cancelled"}),
    "awaiting_approval": frozenset({"queued", "rejected", "expired", "cancelled"}),
    "queued": frozenset({"committing", "cancelled"}),
    "committing": frozenset({"syncing", "failed"}),
    "syncing": frozenset({"verifying", "failed"}),
    "verifying": frozenset({"succeeded", "failed"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "rejected": frozenset(),
    "expired": frozenset(),
    "cancelled": frozenset(),
}

ACTIVE_DEPLOYMENT = ("pending_policy", "awaiting_approval", "queued", "committing", "syncing", "verifying")
CANCELLABLE_DEPLOYMENT = ("pending_policy", "awaiting_approval", "queued")
SUPERSEDABLE_RELEASE = ("eligible", "promoting", "halted", "released")


class IllegalTransition(Exception):
    def __init__(self, kind: str, current: str, wanted: str) -> None:
        super().__init__(f"{kind} cannot go from {current} to {wanted}")
        self.current, self.wanted = current, wanted


def check_release(current: str, wanted: str) -> None:
    if wanted not in RELEASE[current]:
        raise IllegalTransition("release", current, wanted)


def check_deployment(current: str, wanted: str) -> None:
    if wanted not in DEPLOYMENT[current]:
        raise IllegalTransition("deployment", current, wanted)
