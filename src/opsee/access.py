"""Who is calling, and what may they do. Sign-in, sessions, machine tokens and team roles."""

from __future__ import annotations

import base64
import collections
import dataclasses
import hashlib
import hmac
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlencode

from fastapi import Request

from opsee.adapters.http import Http
from opsee.core import NOBODY, Actor, Context, audit
from opsee.db import Conn, Row, many, maybe, one
from opsee.errors import Problem, not_found

SESSION_HOURS = 8
RECENT_MINUTES = 30
SCOPES = ("releases:read", "approvals:read", "incidents:read", "notifications:receipt")
READ_ROLES = ("viewer", "developer", "release_manager", "security_approver")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclasses.dataclass(frozen=True)
class Caller:
    kind: str  # user or token
    id: str
    row: Row
    scopes: tuple[str, ...] = ()
    recent: bool = False

    @property
    def is_admin(self) -> bool:
        return self.kind == "user" and bool(self.row["is_platform_admin"])

    @property
    def actor(self) -> Actor:
        return Actor(self.kind, self.id)


class RateLimit:
    """A sliding minute per key, in this process. OP.see runs one API process; see the limits in the report."""

    def __init__(self, per_minute: int) -> None:
        self._limit = per_minute
        self._seen: dict[str, collections.deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str) -> collections.deque[float]:
        now = time.monotonic()
        if len(self._seen) > 10_000:
            self._seen = {k: v for k, v in self._seen.items() if v and v[-1] > now - 60}
        times = self._seen.setdefault(key, collections.deque())
        while times and times[0] <= now - 60:
            times.popleft()
        return times

    def check(self, key: str) -> None:
        with self._lock:
            times = self._recent(key)
            if len(times) >= self._limit:
                wait = max(1, int(times[0] + 61 - time.monotonic()))
                raise Problem(429, "rate_limited", "Too many requests", retry_after=wait)

    def record(self, key: str) -> None:
        with self._lock:
            self._recent(key).append(time.monotonic())


def cookie_name(ctx: Context) -> str:
    """The `__Host-` prefix makes browsers refuse the cookie from another host or without HTTPS."""
    return "__Host-opsee" if ctx.settings.secure_cookies else "opsee"


def identify(ctx: Context, conn: Conn, request: Request) -> Caller:
    header = request.headers.get("authorization", "")
    if header:
        kind, _, value = header.partition(" ")
        token = maybe(
            conn,
            "SELECT * FROM api_tokens WHERE token_sha256 = %s AND revoked_at IS NULL AND expires_at > now()",
            digest(value.strip()),
        )
        if kind.lower() != "bearer" or token is None:
            raise Problem(401, "not_authenticated", "The token is not valid")
        return Caller("token", str(token["id"]), token, tuple(token["scopes"]))
    session = maybe(conn, "SELECT u.*, s.csrf_token, s.authenticated_at > now() - make_interval(mins => %s) AS recent FROM user_sessions s"
                    " JOIN users u ON u.id = s.user_id WHERE s.id_sha256 = %s AND s.revoked_at IS NULL AND s.expires_at > now()"
                    " AND u.is_active", RECENT_MINUTES, digest(request.cookies.get(cookie_name(ctx), "")))  # fmt: skip
    if session is None:
        raise Problem(401, "not_authenticated", "Sign in first")
    if request.method not in ("GET", "HEAD") and not hmac.compare_digest(
        request.headers.get("x-csrf-token", ""), session["csrf_token"]
    ):
        raise Problem(403, "csrf_failed", "The page is out of date. Reload it and try again")
    return Caller("user", str(session["id"]), session, recent=session["recent"])


def refuse(ctx: Context, caller: Caller, code: str, title: str, request: Request) -> Problem:
    """A refused attempt to change something is worth an audit event of its own."""
    if request.method not in ("GET", "HEAD"):
        with ctx.tx() as conn:
            audit(
                conn,
                caller.actor,
                "access.refused",
                caller.kind,
                caller.id,
                NOBODY,
                method=request.method,
                path=request.url.path,
                code=code,
            )
    return Problem(403, code, title)


def visible(conn: Conn, caller: Caller) -> list[Any]:
    """Services this caller may read. Tokens are for the whole installation and limited by scope."""
    if caller.kind == "token" or caller.is_admin:
        return [r["id"] for r in many(conn, "SELECT id FROM services")]
    return [r["id"] for r in many(conn, "SELECT DISTINCT s.id FROM services s JOIN team_memberships m ON m.team_id = s.team_id"
                                  " WHERE m.user_id = %s", caller.id)]  # fmt: skip


def roles(conn: Conn, caller: Caller, service_id: Any) -> set[str]:
    if caller.kind != "user":
        return set()
    return {r["role"] for r in many(conn, "SELECT m.role::text FROM team_memberships m JOIN services s ON s.team_id = m.team_id"
                                    " WHERE s.id = %s AND m.user_id = %s", service_id, caller.id)}  # fmt: skip


def require_visible(conn: Conn, caller: Caller, service_id: Any) -> None:
    if caller.kind == "user" and not caller.is_admin and not roles(conn, caller, service_id):
        raise not_found()  # do not reveal that it exists


# --- Sign-in with GitHub --------------------------------------------------------------------------


class GitHubSignIn:
    """OAuth authorisation code flow with state and PKCE. The access token is used once and not stored."""

    def __init__(self, web: Http, api: Http, client_id: str, client_secret: str, page: str = "https://github.com") -> None:
        self._web, self._api, self._id, self._secret, self._page = web, api, client_id, client_secret, page

    def address(self, state: str, challenge: str, callback: str) -> str:
        query = {
            "client_id": self._id,
            "redirect_uri": callback,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return f"{self._page}/login/oauth/authorize?" + urlencode(query)

    def identity(self, code: str, verifier: str, callback: str) -> tuple[int, str]:
        form = {
            "client_id": self._id,
            "client_secret": self._secret,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": callback,
        }
        answer = self._web.json("POST", "/login/oauth/access_token", data=form, headers={"Accept": "application/json"})
        token = answer.get("access_token")
        if not token:
            raise Problem(401, "not_authenticated", "GitHub did not accept the sign-in")
        user = self._api.json("GET", "/user", headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        return int(user["id"]), str(user["login"])


def start_sign_in(ctx: Context, sign_in: GitHubSignIn, return_to: str) -> tuple[str, str]:
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    # Only paths on this site: "//host" and "/\host" would lead elsewhere.
    safe = return_to if return_to.startswith("/") and not return_to.startswith(("//", "/\\")) and "\\" not in return_to else "/"
    with ctx.tx() as conn:
        conn.execute("INSERT INTO login_attempts (state_sha256, code_verifier, return_to, expires_at) VALUES (%s,%s,%s, now() + interval '10 minutes')",
                     (digest(state), verifier, safe))  # fmt: skip
    return sign_in.address(state, challenge, f"{ctx.settings.public_url}/api/v1/auth/callback"), state


def finish_sign_in(ctx: Context, sign_in: GitHubSignIn, code: str, state: str, browser_state: str) -> tuple[str, str]:
    """Returns the new session value and the page to open. The state must come from this browser."""
    refused = Problem(401, "not_authenticated", "The sign-in did not work. Start again")
    if not state or not hmac.compare_digest(state.encode(), browser_state.encode()):
        raise refused
    with ctx.tx() as conn:
        attempt = maybe(
            conn, "DELETE FROM login_attempts WHERE state_sha256 = %s RETURNING *, expires_at > now() AS valid", digest(state)
        )
    if attempt is None or not attempt["valid"]:
        raise refused
    github_id, login = sign_in.identity(code, attempt["code_verifier"], f"{ctx.settings.public_url}/api/v1/auth/callback")
    with ctx.tx() as conn:
        user = maybe(
            conn, "UPDATE users SET github_login = %s WHERE github_user_id = %s AND is_active RETURNING id", login, github_id
        )
        if user is not None:
            return create_session(conn, user["id"])[0], attempt["return_to"]
        # Only people an administrator has added. Somebody else trying is worth remembering.
        audit(conn, Actor("github", str(github_id)), "session.refused", "user", NOBODY, NOBODY, github_login=login[:100])
    raise refused


def create_session(conn: Conn, user_id: Any) -> tuple[str, str]:
    value, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    conn.execute("INSERT INTO user_sessions (id_sha256, user_id, csrf_token, expires_at) VALUES (%s,%s,%s, now() + make_interval(hours => %s))",
                 (digest(value), user_id, csrf, SESSION_HOURS))  # fmt: skip
    audit(conn, Actor("user", str(user_id)), "session.started", "user", user_id, user_id)
    return value, csrf


def issue_token(conn: Conn, name: str, scopes: list[str], days: int, admin: Actor) -> tuple[Row, str]:
    value = "opsee_" + secrets.token_urlsafe(32)
    row = one(conn, "INSERT INTO api_tokens (name, token_sha256, scopes, created_by, expires_at) VALUES (%s,%s,%s,%s, now() + make_interval(days => %s))"
              " RETURNING id, name, scopes, expires_at", name, digest(value), scopes, admin.id, days)  # fmt: skip
    audit(conn, admin, "token.issued", "token", row["id"], row["id"], name=name, scopes=scopes)
    return row, value
