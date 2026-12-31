"""Creates ./secrets with random values. Existing files are never changed. The folder is ignored by Git.

Values that come from elsewhere (GitHub App keys, the OAuth client, the Argo CD token, the Telegram bot) start as empty files.
"""

import pathlib
import secrets

FOLDER = pathlib.Path(__file__).parents[1] / "secrets"
RANDOM = ("database_password", "service_password", "reader_webhook", "deployer_webhook", "event_key", "grafana_admin")
EMPTY = ("oauth_client", "reader_app.pem", "deployer_app.pem", "argocd_access", "telegram_bot", "telegram_chat", "opsee_access")


def write(name: str, value: str) -> str:
    path = FOLDER / name
    if not path.exists():
        path.write_text(value, encoding="utf-8")
        path.chmod(0o644)  # containers read them as user 10001; the folder itself is closed to others
        print(f"created {name}")
    return path.read_text(encoding="utf-8")


def main() -> None:
    FOLDER.mkdir(exist_ok=True)
    FOLDER.chmod(0o700)
    for name in RANDOM:
        write(name, secrets.token_urlsafe(32))
    for name, user, key in (("owner_url", "opsee_owner", "database_password"), ("database_url", "opsee_app", "service_password")):
        write(name, f"postgresql://{user}:{(FOLDER / key).read_text(encoding='utf-8')}@postgres:5432/opsee")
    for name in EMPTY:
        write(name, "")
    missing = [n for n in EMPTY if not (FOLDER / n).stat().st_size]
    if missing:
        print("still empty, see docs/runbooks/setup.md:", ", ".join(missing))


if __name__ == "__main__":
    main()
