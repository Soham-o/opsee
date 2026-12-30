"""Imports the workflows and their credentials into a new n8n. Runs where the `n8n` command is available.

Values come from the environment. NAME_FILE may name a file instead, which is how Compose passes secrets.
Running it again replaces the workflows and credentials with the ones from Git.
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile

FOLDER = pathlib.Path(__file__).parent / "workflows"


def value(name: str, default: str = "") -> str:
    path = os.environ.get(f"{name}_FILE")
    found = pathlib.Path(path).read_text(encoding="utf-8").strip() if path else os.environ.get(name, default)
    if not found:
        sys.exit(f"set {name} or {name}_FILE")
    return found


def n8n(*command: str) -> None:
    run = subprocess.run([os.environ.get("N8N_COMMAND", "n8n"), *command], capture_output=True, text=True, check=False)
    if run.returncode:
        sys.exit(f"n8n {command[0]} failed:\n{run.stdout[-1500:]}{run.stderr[-1500:]}")


def main() -> None:
    replace = {"__OPSEE_URL__": value("OPSEE_URL"), "__PUBLIC_URL__": value("OPSEE_PUBLIC_URL"), "__CHAT_ID__": value("CHAT_ID")}
    credentials = [
        {"id": "opsee-event-key", "name": "OP.see event-key", "type": "crypto", "data": {"hmacSecret": value("EVENT_KEY")}},
        {"id": "opsee-token", "name": "OP.see token", "type": "httpHeaderAuth", "data": {"name": "Authorization", "value": f"Bearer {value('OPSEE_ACCESS')}"}},
        {"id": "opsee-channel", "name": "OP.see channel", "type": "telegramApi",
         "data": {"accessToken": value("CHANNEL_KEY"), **({"baseUrl": os.environ["CHANNEL_URL"]} if os.environ.get("CHANNEL_URL") else {})}},
    ]  # fmt: skip
    with tempfile.TemporaryDirectory() as name:  # readable by this user only; removed at the end
        folder = pathlib.Path(name)
        ready = folder / "workflows"
        ready.mkdir()
        identifiers = []
        for file in sorted(FOLDER.glob("*.json")):
            text = file.read_text(encoding="utf-8")
            for old, new in replace.items():
                text = text.replace(old, new)
            (ready / file.name).write_text(text, encoding="utf-8")
            identifiers.append(json.loads(text)["id"])
        (folder / "credentials.json").write_text(json.dumps(credentials), encoding="utf-8")
        n8n("import:credentials", f"--input={folder}/credentials.json")
        n8n("import:workflow", "--separate", f"--input={ready}")
        # A workflow can only be switched on after the ones it calls.
        order = {"opseeSendMsg0001": 0, "opseeReceive0001": 2}
        for identifier in sorted(identifiers, key=lambda i: order.get(i, 1)):
            n8n("publish:workflow", f"--id={identifier}")
    print(f"{len(identifiers)} workflows are ready. Restart n8n to activate them.")


if __name__ == "__main__":
    main()
