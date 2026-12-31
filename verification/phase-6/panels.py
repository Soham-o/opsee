"""Asks a running Prometheus every question that the two Grafana dashboards ask, for every environment.

python verification/phase-6/panels.py [http://127.0.0.1:9190]     exit code 1 if a panel would stay empty

A panel that counts something rare, such as rejected webhooks, may be empty for a good reason. Those are named below.
"""

import json
import pathlib
import sys

import httpx2

ROOT = pathlib.Path(__file__).parents[2]
MAY_BE_EMPTY = {"Failed jobs", "Webhooks"}


def ask(server: str, query: str) -> list[tuple[dict[str, str], float]]:
    found = httpx2.get(f"{server}/api/v1/query", params={"query": query}, timeout=20).raise_for_status().json()["data"]["result"]
    return [(r["metric"], float(r["value"][1])) for r in found if r["value"][1] != "NaN"]


def main() -> int:
    server = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:9190"
    empty = 0
    for name in ("services", "control-plane"):
        board = json.loads((ROOT / f"observability/grafana/dashboards/{name}.json").read_text(encoding="utf-8"))
        variables = board["templating"]["list"]
        for place in [o["value"] for o in variables[0]["options"]] if variables else [""]:
            for panel in board["panels"]:
                for target in panel["targets"]:
                    series = ask(server, target["expr"].replace("$environment", place))
                    expected = panel["title"] in MAY_BE_EMPTY
                    empty += not series and not expected
                    values = ", ".join(f"{' '.join(v for k, v in sorted(m.items()) if k in ('service', 'digest', 'environment', 'status', 'gate', 'outcome', 'method', 'exported_job'))} {x:.4g}".strip() for m, x in series[:6])
                    print(f"{'ok   ' if series else 'none ' if expected else 'EMPTY'} {board['title']} {place} | {panel['title']} | {values}")
    print(f"{empty} panels without data")
    return bool(empty)


if __name__ == "__main__":
    sys.exit(main())
