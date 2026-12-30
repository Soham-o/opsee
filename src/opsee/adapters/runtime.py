"""What runs: Argo CD, health addresses, Prometheus, and messages to n8n."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import ipaddress
import socket
import time
from collections.abc import Callable, Sequence
from typing import ClassVar
from urllib.parse import urlsplit

import httpx2

from opsee.adapters.http import Http
from opsee.errors import TemporaryFailure
from opsee.ports import AppState, Probe


class ArgoCd:
    """Read only. The token may `get` applications and nothing else."""

    def __init__(self, http: Http, token: str) -> None:
        self._http, self._token = http, token

    def state(self, app: str) -> AppState:
        data = self._http.json(
            "GET", f"/api/v1/applications/{app}", params={"refresh": "normal"}, headers={"Authorization": f"Bearer {self._token}"}
        )
        status = data.get("status") or {}
        sync = status.get("sync") or {}
        return AppState(sync.get("status") == "Synced", (status.get("health") or {}).get("status", "Unknown"), sync.get("revision", ""),
                        tuple((status.get("summary") or {}).get("images") or ()))  # fmt: skip


class HealthProbe:
    """Fetches an address an administrator registered. Never one from evidence, Git or a webhook."""

    def __init__(
        self, allow_private: bool = False, transport: httpx2.BaseTransport | None = None, hosts: Sequence[str] = ()
    ) -> None:
        self._allow_private, self._hosts = allow_private, frozenset(hosts)
        self._client = httpx2.Client(timeout=5, follow_redirects=False, transport=transport)

    def _is_allowed(self, host: str) -> bool:
        """Cluster and metadata addresses are refused unless the operator allows private ones."""
        try:
            found = {ipaddress.ip_address(str(i[4][0])) for i in socket.getaddrinfo(host, None)}
        except (OSError, ValueError):
            return False
        return bool(found) and all(
            (a.is_global or self._allow_private) and not a.is_link_local and not a.is_multicast for a in found
        )

    def check(self, url: str) -> Probe:
        parts = urlsplit(url)
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username
            or (self._hosts and parts.hostname not in self._hosts)
        ):
            return Probe("http", False, {"error": "the address is not allowed"})
        if not self._is_allowed(parts.hostname):
            return Probe("http", False, {"error": "the address is not reachable or not allowed"})
        start = time.monotonic()
        try:
            status = self._client.get(url).status_code
        except httpx2.HTTPError as error:
            return Probe("http", False, {"error": type(error).__name__})
        return Probe("http", status == 200, {"status": status, "milliseconds": round((time.monotonic() - start) * 1000)})


class Prometheus:
    """Error rate and latency. Too little traffic is "unknown", which never counts as healthy."""

    # Probes and scrapes always succeed. Counting them would hide errors behind fake good traffic.
    REAL = 'route!~"/healthz|/readyz|/metrics|/version|unmatched"'
    QUERIES: ClassVar[dict[str, str]] = {
        "requests": 'sum(increase(http_requests_total{{service="{s}",environment="{e}",digest="{d}",{r}}}[{w}s]))',
        "errors": 'sum(increase(http_requests_total{{service="{s}",environment="{e}",digest="{d}",{r},status=~"5.."}}[{w}s]))',
        "p95": 'histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{{service="{s}",environment="{e}",digest="{d}",{r}}}[{w}s])))',
    }

    def __init__(self, http: Http, min_requests: int = 20, max_error_rate: float = 0.02, max_p95: float = 1.0,
                 now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC)) -> None:  # fmt: skip
        self._http, self._min, self._errors, self._p95, self._now = http, min_requests, max_error_rate, max_p95, now

    def _value(self, name: str, service: str, environment: str, digest: str, window: int) -> float | None:
        query = self.QUERIES[name].format(s=service, e=environment, w=window, r=self.REAL, d=digest.removeprefix("sha256:")[:12])
        data = self._http.json("GET", "/api/v1/query", params={"query": query})
        if data.get("status") != "success":
            raise TemporaryFailure("Prometheus could not answer")
        result = data["data"]["result"]
        value = float(result[0]["value"][1]) if result else None
        return None if value is None or value != value else value

    def check(self, service: str, environment: str, digest: str, since: dt.datetime) -> list[Probe]:
        """Only traffic of this digest counts: the old version's good answers would hide the errors of the new one.

        An outage raises TemporaryFailure: the deployment waits, and fails at its deadline.
        """
        window = max(30, min(900, int((self._now() - since).total_seconds())))
        requests = self._value("requests", service, environment, digest, window) or 0.0
        if requests < self._min:
            raise TemporaryFailure(f"only {requests:.0f} requests in {window} s, which says nothing about health")
        rate = (self._value("errors", service, environment, digest, window) or 0.0) / requests
        p95 = self._value("p95", service, environment, digest, window)
        observed = {"requests": round(requests), "error_rate": round(rate, 4), "p95_seconds": p95, "window_seconds": window}
        return [Probe("metric", rate <= self._errors and p95 is not None and p95 <= self._p95, observed)]


class NoMetrics:
    """Used when no Prometheus is configured. It adds no check and says so nowhere as a pass."""

    def check(self, service: str, environment: str, digest: str, since: dt.datetime) -> list[Probe]:
        return []


def signature(secret: str, timestamp: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


class N8n:
    def __init__(self, http: Http, path: str, secret: str) -> None:
        self._http, self._path, self._secret = http, path, secret

    def send(self, event_id: str, body: bytes) -> None:
        timestamp = str(int(time.time()))
        headers = {"Content-Type": "application/json", "X-Opsee-Event-Id": event_id, "X-Opsee-Timestamp": timestamp,
                   "X-Opsee-Signature": signature(self._secret, timestamp, body)}  # fmt: skip
        self._http.request("POST", self._path, content=body, headers=headers, ok=(200, 202, 204))


class NoNotifier:
    def send(self, event_id: str, body: bytes) -> None:
        raise TemporaryFailure("no n8n address is configured")
