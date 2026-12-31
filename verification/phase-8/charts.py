"""Draws docs/images/charts from the stored results. Nothing is typed in here except the limits, with their source.

python verification/phase-8/charts.py
"""

from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).parents[2]
OUT = ROOT / "docs/images/charts"
WEBHOOK_LIMIT, READ_LIMIT = 1000, 300  # ms, NFR-4 and NFR-5 in docs/PRD.md
RECOVERY_LIMIT = 600  # seconds, NFR-2 in docs/PRD.md
MODES = {
    "light": {"back": "#ffffff", "text": "#191919", "quiet": "#666666", "grid": "#e4e4e4", "bar": "#257de0"},
    "dark": {"back": "#191919", "text": "#efefef", "quiet": "#9c9c9c", "grid": "#333333", "bar": "#338ced"},
}
READS = {
    "read detail": "Release page",
    "read approvals": "Approval list",
    "read audit": "Audit trail",
    "read list": "Release list",
    "read timeline": "Timeline of a release",
    "read report": "Delivery report",
    "read incidents": "Incident list",
}
PARTS = {
    "github": "GitHub",
    "argocd-controller": "Argo CD controller",
    "argocd-server": "Argo CD server",
    "argocd-repo": "Argo CD repository server",
    "redis": "Redis",
    "prometheus": "Prometheus",
    "worker": "Worker",
    "database": "PostgreSQL, stopped",
}
Row = tuple[str, float, float]  # name, value, limit
WIDTH, LEFT, RIGHT, TOP, STEP = 800, 230, 740, 96, 32


def draw(title: str, note: str, rows: list[Row], end: int, every: int, unit: str, mode: str) -> str:
    c = MODES[mode]
    bottom = TOP + STEP * len(rows)
    scale = (RIGHT - LEFT) / end
    font = "font-family=\"system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif\""
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {bottom + 48}" role="img" aria-label="{title}" {font} font-size="13">',
        f'<rect width="{WIDTH}" height="{bottom + 48}" fill="{c["back"]}"/>',
        f'<text x="24" y="32" font-size="17" font-weight="600" fill="{c["text"]}">{title}</text>',
        f'<text x="24" y="53" fill="{c["quiet"]}">{note}</text>',
    ]
    for tick in range(0, end + 1, every):
        x = LEFT + tick * scale
        parts.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{TOP}" y2="{bottom}" stroke="{c["grid"]}"/>')
        parts.append(f'<text x="{x:.1f}" y="{bottom + 20}" text-anchor="middle" fill="{c["quiet"]}">{tick:,}</text>')
    parts.append(f'<text x="{LEFT - 14}" y="{bottom + 20}" text-anchor="end" fill="{c["quiet"]}">{unit}</text>')
    for i, (name, value, _) in enumerate(rows):
        y, long = TOP + i * STEP + 7, max(value * scale, 4)
        parts.append(f'<text x="{LEFT - 14}" y="{y + 13}" text-anchor="end" fill="{c["text"]}">{name}</text>')
        parts.append(f'<path d="M{LEFT} {y}h{long - 4:.1f}a4 4 0 0 1 4 4v10a4 4 0 0 1 -4 4h-{long - 4:.1f}z" fill="{c["bar"]}"/>')
        parts.append(f'<text x="{LEFT + long + 8:.1f}" y="{y + 13}" fill="{c["text"]}">{int(value + 0.5)}</text>')
    start = 0
    while start < len(rows):  # one line for neighbours with the same limit
        limit = rows[start][2]
        stop = next((i for i in range(start, len(rows)) if rows[i][2] != limit), len(rows))
        x, y = LEFT + limit * scale, TOP + start * STEP
        parts.append(
            f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{y}" y2="{TOP + stop * STEP}" stroke="{c["quiet"]}" stroke-width="1.5" stroke-dasharray="6 4"/>'
        )
        side = 'text-anchor="end"' if limit > end * 0.6 else ""
        away = -8 if side else 8
        parts.append(
            f'<text x="{x + away:.1f}" y="{y + 20}" {side} fill="{c["quiet"]}">Limit {limit:,} {"ms" if unit.startswith("ms") else "s"}</text>'
        )
        start = stop
    return "\n".join([*parts, "</svg>"]) + "\n"


def load_rows() -> list[Row]:
    found = json.loads((ROOT / "verification/phase-8/load-results.json").read_text(encoding="utf-8"))
    reads = sorted(((READS[k], v["p95_ms"], READ_LIMIT) for k, v in found.items() if k.startswith("read ")), key=lambda r: -r[1])
    return [("Webhook received", found["webhooks"]["p95_ms"], WEBHOOK_LIMIT), *reads]


def recovery_rows() -> list[Row]:
    text = (ROOT / "verification/e2e/results/cluster.txt").read_text(encoding="utf-8")
    killed = re.findall(r"^recovered after (\d+) s$", text, re.M)
    rows = [(PARTS[k], float(s), RECOVERY_LIMIT) for k, s in re.findall(r"^([a-z-]+): succeeded after (\d+) s$", text, re.M)]
    assert len(killed) == 1
    assert len(rows) == len(PARTS)
    return [("Worker killed during a commit", float(killed[0]), RECOVERY_LIMIT), *sorted(rows, key=lambda r: -r[1])]


def files() -> dict[str, str]:
    made = {}
    for mode in MODES:
        made[f"speed-{mode}.svg"] = draw(
            "95 of 100 requests are faster than this",
            "1,000 stored releases, one API process, 20 webhooks or 10 readers at once. Shorter is better.",
            load_rows(), 1000, 200, "ms", mode)  # fmt: skip
        made[f"recovery-{mode}.svg"] = draw(
            "Time to finish the release after a part came back",
            "One run on a disposable test cluster, with stand-ins for GitHub. Shorter is better.",
            recovery_rows(), 600, 100, "seconds", mode)  # fmt: skip
    return made


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in files().items():
        (OUT / name).write_text(text, encoding="utf-8")
