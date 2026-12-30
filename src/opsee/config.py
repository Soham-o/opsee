"""Settings from the environment. Secrets are read from files, so they do not show up in process lists."""

from __future__ import annotations

import os
import pathlib
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    database_url: str = "dbname=opsee"
    database_role: str | None = "opsee_app"
    service_password: SecretStr = SecretStr("")  # used by `migrate` only: the password that API and worker sign in with
    public_url: str = "http://localhost:8080"
    demo_mode: bool = False
    secure_cookies: bool = True
    oauth_client_id: str = ""
    oauth_client_secret: SecretStr = SecretStr("")
    reader_webhook_secret: SecretStr = SecretStr("")
    deployer_webhook_secret: SecretStr = SecretStr("")
    reader_app_id: str = ""
    reader_app_key: SecretStr = SecretStr("")
    deployer_app_id: str = ""
    deployer_app_key: SecretStr = SecretStr("")
    github_api_url: str = "https://api.github.com"
    github_web_url: str = "https://github.com"
    registry_url: str = "https://ghcr.io"
    allow_private_health: bool = False
    health_hosts: str = ""  # comma-separated; if set, health addresses on other hosts are refused
    gitops_repository: str = "Soham-o/opsee-gitops"
    gitops_branch: str = "main"
    argocd_url: str = "http://argocd-server"
    argocd_token: SecretStr = SecretStr("")
    prometheus_url: str = ""
    otlp_endpoint: str = ""
    n8n_url: str = ""
    n8n_event_secret: SecretStr = SecretStr("")
    trivy_command: str = "trivy"
    trivy_cache: str = "/var/cache/trivy"
    static_dir: str = ""
    sync_timeout_seconds: int = Field(600, ge=1)
    health_window_seconds: int = Field(60, ge=0)
    poll_seconds: int = Field(5, ge=0)
    evidence_attempts: int = Field(5, ge=1)
    notification_attempts: int = Field(8, ge=1)
    changes_per_minute: int = Field(60, ge=1)
    logins_per_minute: int = Field(10, ge=1)


def load(env: Mapping[str, str] | None = None) -> Settings:
    """OPSEE_NAME sets a value. OPSEE_NAME_FILE names a file that holds it. Unknown names are an error."""
    source = os.environ if env is None else env
    values: dict[str, str] = {}
    for key, value in source.items():
        if not key.startswith("OPSEE_"):
            continue
        name = key.removeprefix("OPSEE_").lower()
        if name.endswith("_file"):
            name, value = name.removesuffix("_file"), pathlib.Path(value).read_text(encoding="utf-8").strip()
        if name in values:
            raise ValueError(f"{name} is set twice")
        values[name] = value
    return Settings.model_validate(values)
