"""What OP.see needs from the outside world. Tests replace these; nothing else is replaced."""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Sequence
from typing import Any, Protocol

from opsee.db import Conn, Row


@dataclasses.dataclass(frozen=True)
class Job:
    id: int
    name: str
    conclusion: str | None
    failed_step: str | None = None
    started_at: dt.datetime | None = None
    completed_at: dt.datetime | None = None


@dataclasses.dataclass(frozen=True)
class Run:
    """One workflow run, as the GitHub API reports it. Never built from a webhook body."""

    id: int
    attempt: int
    repository_id: int
    workflow_path: str
    event: str
    head_branch: str | None
    head_sha: str
    status: str
    conclusion: str | None
    author_id: int
    called_workflows: tuple[tuple[str, str], ...] = ()  # (path, commit) of reusable workflows
    pull_request: int | None = None
    started_at: dt.datetime | None = None
    completed_at: dt.datetime | None = None
    jobs: tuple[Job, ...] = ()
    failed_tests: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class Proof:
    """One piece of evidence, ready to be stored."""

    kind: str
    status: str  # verified or invalid
    summary: dict[str, Any]
    report: bytes
    verified_by: str
    tool_version: str
    data_version: str | None = None


@dataclasses.dataclass(frozen=True)
class AppState:
    """What Argo CD says about one application."""

    synced: bool
    health: str
    revision: str
    images: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class Probe:
    check_type: str
    passed: bool
    observed: dict[str, Any]


@dataclasses.dataclass(frozen=True)
class GitOpsFile:
    digest: str | None
    blob: str


class GitHub(Protocol):
    def run(self, repository: str, run_id: int) -> Run: ...
    def runs_since(self, repository: str, cursor: str | None) -> tuple[Sequence[int], str]: ...


class Registry(Protocol):
    def digest(self, image: str, tag: str) -> str | None: ...


class Attestations(Protocol):
    def verify(self, service: Row, artifact: Row, trusted_commits: Sequence[str]) -> list[Proof]: ...


class Scanner(Protocol):
    def scan(self, image: str, digest: str) -> Proof: ...


class GitOps(Protocol):
    def read(self, path: str) -> GitOpsFile: ...
    def find_commit(self, path: str, deployment_id: str) -> str | None: ...
    def write_digest(self, path: str, image: str, digest: str, message: str) -> str: ...


class Argo(Protocol):
    def state(self, app: str) -> AppState: ...


class Health(Protocol):
    def check(self, url: str) -> Probe: ...


class Metrics(Protocol):
    def check(self, service: str, environment: str, digest: str, since: dt.datetime) -> list[Probe]: ...


class Notifier(Protocol):
    def send(self, event_id: str, body: bytes) -> None: ...


class JobQueue(Protocol):
    def enqueue(self, conn: Conn, task: str, *, key: str | None = None, delay: int = 0, **args: str | int) -> None: ...
