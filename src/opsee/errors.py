"""Expected refusals. Each has a stable code that clients can rely on."""

from __future__ import annotations


class Problem(Exception):
    def __init__(self, status: int, code: str, title: str, detail: str = "", retry_after: int | None = None) -> None:
        super().__init__(f"{code}: {title}")
        self.status, self.code, self.title, self.detail, self.retry_after = status, code, title, detail, retry_after


def not_found() -> Problem:
    return Problem(404, "not_found", "Not found")


def conflict(code: str, title: str, detail: str = "") -> Problem:
    return Problem(409, code, title, detail)


def invalid(code: str, title: str, detail: str = "") -> Problem:
    return Problem(422, code, title, detail)


class TemporaryFailure(Exception):
    """An outside system did not answer usefully. Try again; this is never a verdict."""


class RateLimited(TemporaryFailure):
    def __init__(self, message: str, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = retry_after
