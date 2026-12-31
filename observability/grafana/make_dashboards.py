"""Writes the Grafana dashboards. Edit this file, run it, and commit both; a test compares them."""

from __future__ import annotations

import json
import pathlib
from typing import Any

FOLDER = pathlib.Path(__file__).parent / "dashboards"
SOURCE = {"type": "prometheus", "uid": "prometheus"}
REAL = 'route!~"/healthz|/readyz|/metrics|/version|unmatched"'
PLACE = 'environment="$environment"'


def panel(number: int, title: str, about: str, queries: list[tuple[str, str]], unit: str = "short", kind: str = "timeseries", width: int = 12, height: int = 8,
          thresholds: list[tuple[str, float | None]] | None = None, scale: float | None = None) -> dict[str, Any]:  # fmt: skip
    steps = [{"color": c, "value": v} for c, v in thresholds or [("text", None)]]
    options: dict[str, Any] = {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}}
    if kind == "stat":
        options = {"colorMode": "value", "graphMode": "none", "reduceOptions": {"calcs": ["lastNotNull"]}}
    custom = {"axisSoftMax": scale} if scale else {}  # a flat zero would otherwise get an axis up to 10000%
    return {"id": number, "title": title, "description": about, "type": kind, "datasource": SOURCE, "gridPos": {"w": width, "h": height, "x": 0, "y": 0},
            "fieldConfig": {"defaults": {"unit": unit, "min": 0, "noValue": "no data", "thresholds": {"mode": "absolute", "steps": steps}, "custom": custom}, "overrides": []}, "options": options,
            "targets": [{"refId": chr(65 + i), "datasource": SOURCE, "expr": q, "legendFormat": name} for i, (q, name) in enumerate(queries)]}  # fmt: skip


def dashboard(uid: str, title: str, panels: list[dict[str, Any]], variables: list[dict[str, Any]]) -> dict[str, Any]:
    x = y = row = 0
    for item in panels:
        place = item["gridPos"]
        if x + place["w"] > 24:
            x, y, row = 0, y + row, 0
        place["x"], place["y"] = x, y
        x, row = x + place["w"], max(row, place["h"])
    return {"uid": uid, "title": title, "tags": ["opsee"], "timezone": "browser", "schemaVersion": 41, "refresh": "10s", "editable": False,
            "time": {"from": "now-1h", "to": "now"}, "templating": {"list": variables}, "panels": panels}  # fmt: skip


BAD_ABOVE_ZERO: list[tuple[str, float | None]] = [("green", None), ("red", 1)]
SERVICES = dashboard("opsee-services", "Services", [
    panel(1, "Error rate", "Share of real requests answered with 5xx. A deployment fails above 2%.",
          [(f'sum by (service, digest) (rate(http_requests_total{{{PLACE},{REAL},status=~"5.."}}[1m])) / sum by (service, digest) (rate(http_requests_total{{{PLACE},{REAL}}}[1m])) or sum by (service, digest) (rate(http_requests_total{{{PLACE},{REAL}}}[1m])) * 0', "{{service}} {{digest}}")], "percentunit", scale=0.05),
    panel(2, "Slowest 5% of requests", "95th percentile. A deployment fails above 1 second.",
          [(f"histogram_quantile(0.95, sum by (le, service, digest) (rate(http_request_duration_seconds_bucket{{{PLACE},{REAL}}}[1m])))", "{{service}} {{digest}}")], "s"),
    panel(3, "Requests per second", "Without health checks and scrapes. The colour changes with the version.",
          [(f"sum by (service, digest) (rate(http_requests_total{{{PLACE},{REAL}}}[1m]))", "{{service}} {{digest}}")], "reqps"),
    panel(4, "Memory", "Resident memory. The limit is 128 MB.", [(f"process_resident_memory_bytes{{{PLACE}}}", "{{service}} {{digest}}")], "bytes"),
    panel(5, "Test faults switched on", "Above zero means that somebody is testing a failure on purpose.", [(f"max by (service) (app_fault_injection_enabled{{{PLACE}}})", "{{service}}")],
          kind="stat", width=24, height=4, thresholds=BAD_ABOVE_ZERO),
], [{"name": "environment", "label": "Environment", "type": "custom", "query": "prod-sim,staging,dev", "current": {"text": "prod-sim", "value": "prod-sim"},
     "options": [{"text": e, "value": e, "selected": e == "prod-sim"} for e in ("prod-sim", "staging", "dev")]}])  # fmt: skip

OPSEE = dashboard("opsee-control-plane", "OP.see itself", [
    panel(1, "Critical incidents", "Each one waits for a person.", [('max(opsee_open_incidents{severity="critical"})', "")], kind="stat", width=6, height=5, thresholds=BAD_ABOVE_ZERO),
    panel(2, "Open incidents", "All severities.", [("sum(max by (severity) (opsee_open_incidents))", "")], kind="stat", width=6, height=5),
    panel(3, "Approvals waiting", "", [("max(opsee_pending_approvals)", "")], kind="stat", width=6, height=5),
    panel(4, "Since the last look at GitHub", "Two minutes is normal. Webhooks can be lost; this is the safety net.", [("max(opsee_reconciler_lag_seconds)", "")], "s", "stat", 6, 5,
          [("green", None), ("orange", 300), ("red", 600)]),
    panel(5, "Finished deployments per hour", "", [("sum by (environment, status) (increase(opsee_deployments_total[1h]))", "{{environment}} {{status}}")]),
    panel(6, "Policy verdicts per hour", "", [("sum by (gate, outcome) (increase(opsee_policy_outcomes_total[1h]))", "{{gate}} {{outcome}}")]),
    panel(7, "Time from request to result", "Median per environment, including the wait for approval.",
          [("histogram_quantile(0.5, sum by (le, environment) (rate(opsee_deployment_duration_seconds_bucket[1h])))", "{{environment}}")], "s"),
    panel(8, "API response time, slowest 5%", "The target for reading is 300 ms.",
          [("histogram_quantile(0.95, sum by (le, method) (rate(opsee_http_request_seconds_bucket[5m])))", "{{method}}")], "s"),
    panel(9, "Webhooks", "Rejected signatures appear here first.", [("sum by (outcome) (increase(opsee_webhook_deliveries_total[1h]))", "{{outcome}}")]),
    panel(10, "Failed jobs", "They are repeated up to five times.", [("sum by (exported_job) (increase(opsee_job_failures_total[1h]))", "{{exported_job}}")]),
], [])  # fmt: skip


def files() -> dict[str, str]:
    return {
        f"{name}.json": json.dumps(content, indent=1) + "\n" for name, content in (("services", SERVICES), ("control-plane", OPSEE))
    }


if __name__ == "__main__":
    for name, text in files().items():
        (FOLDER / name).write_text(text, encoding="utf-8")
