"""One HTTP helper for every outside system: timeouts, bounded size, and errors sorted into two kinds."""

from __future__ import annotations

import json
from typing import Any

import httpx2

from opsee.errors import RateLimited, TemporaryFailure

LIMIT = 10 * 1024 * 1024


class Http:
    def __init__(self, base: str, timeout: float = 10, transport: httpx2.BaseTransport | None = None) -> None:
        # Redirects are off: a trusted address must not be able to send a token elsewhere.
        self._client = httpx2.Client(base_url=base, timeout=timeout, follow_redirects=False, transport=transport,
                                     headers={"User-Agent": "opsee"})  # fmt: skip

    def request(
        self, method: str, path: str, *, headers: dict[str, str] | None = None, ok: tuple[int, ...] = (200,), **kwargs: Any
    ) -> httpx2.Response:
        """Return an expected answer. Raise TemporaryFailure for everything that may be different next time."""
        try:
            with self._client.stream(method, path, headers=headers, **kwargs) as response:
                body = b""
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > LIMIT:
                        raise TemporaryFailure(f"{method} {path}: answer is too large")
        except httpx2.HTTPError as error:
            raise TemporaryFailure(f"{method} {path}: {type(error).__name__}") from error
        answer = httpx2.Response(response.status_code, headers={k: v for k, v in response.headers.items() if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")},
                                 content=body, request=response.request)  # fmt: skip
        if answer.status_code in ok:
            return answer
        wait = answer.headers.get("retry-after", "")
        limited = answer.status_code == 429 or (
            answer.status_code == 403 and (wait or answer.headers.get("x-ratelimit-remaining") == "0")
        )
        if limited:
            raise RateLimited(f"{method} {path}: rate limited", int(wait) if wait.isdigit() else 60)
        raise TemporaryFailure(f"{method} {path}: HTTP {answer.status_code}")

    def json(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            return json.loads(self.request(method, path, **kwargs).content)
        except ValueError as error:
            raise TemporaryFailure(f"{method} {path}: not JSON") from error
