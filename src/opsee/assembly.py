"""Puts the real parts together. Tests build a Context themselves and never call this."""

from __future__ import annotations

import procrastinate

from opsee.access import GitHubSignIn
from opsee.adapters.evidence import GhAttestations, Trivy
from opsee.adapters.github import Ghcr, GitHubApp, GitHubGitOps, GitHubRuns
from opsee.adapters.http import Http
from opsee.adapters.runtime import ArgoCd, HealthProbe, N8n, NoMetrics, NoNotifier, Prometheus
from opsee.config import Settings
from opsee.core import Context
from opsee.db import open_pool
from opsee.worker import ProcrastinateQueue, create_app


def connector(settings: Settings) -> procrastinate.SyncPsycopgConnector:
    return procrastinate.SyncPsycopgConnector(conninfo=settings.database_url)


def build(settings: Settings, *, size: int = 10) -> Context:
    api = Http(settings.github_api_url)
    reader = GitHubApp(api, settings.reader_app_id, settings.reader_app_key.get_secret_value())
    deployer = GitHubApp(api, settings.deployer_app_id, settings.deployer_app_key.get_secret_value())
    jobs = create_app(connector(settings), lambda: _unused())
    return Context(
        settings=settings,
        pool=open_pool(settings.database_url, size=size, role=settings.database_role),
        queue=ProcrastinateQueue(jobs),
        github=GitHubRuns(reader),
        registry=Ghcr(Http(settings.registry_url)),
        attestations=GhAttestations(reader.token if settings.reader_app_id else None),
        scanner=Trivy(settings.trivy_command, settings.trivy_cache),
        gitops=GitHubGitOps(deployer, settings.gitops_repository, settings.gitops_branch),
        argo=ArgoCd(Http(settings.argocd_url), settings.argocd_token.get_secret_value()),
        health=HealthProbe(settings.allow_private_health, hosts=[h for h in settings.health_hosts.split(",") if h]),
        metrics=Prometheus(Http(settings.prometheus_url)) if settings.prometheus_url else NoMetrics(),
        notifier=N8n(Http(settings.n8n_url), "/webhook/opsee", settings.n8n_event_secret.get_secret_value())
        if settings.n8n_url
        else NoNotifier(),
    )


def _unused() -> Context:
    raise RuntimeError("this process only adds jobs; `opsee worker` runs them")


def sign_in(settings: Settings) -> GitHubSignIn:
    secret = settings.oauth_client_secret.get_secret_value()
    return GitHubSignIn(
        Http(settings.github_web_url), Http(settings.github_api_url), settings.oauth_client_id, secret, settings.github_web_url
    )
