"""Files that must agree with each other."""

from __future__ import annotations

import importlib.util
import pathlib
import re
import shutil

import pytest
import yaml
from conftest import Rig

from opsee import cli
from opsee.telemetry import REGISTRY

ROOT = pathlib.Path(__file__).parents[1]


@pytest.mark.parametrize(
    ("script", "folder"),
    [
        ("observability/grafana/make_dashboards.py", "observability/grafana/dashboards"),
        ("automation/n8n/make_workflows.py", "automation/n8n/workflows"),
        ("verification/phase-8/charts.py", "docs/images/charts"),
    ],
)
def test_generated_files_are_up_to_date(script: str, folder: str) -> None:
    spec = importlib.util.spec_from_file_location("maker", ROOT / script)
    assert spec
    assert spec.loader
    maker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(maker)
    made = maker.files()
    assert {p.name: p.read_text(encoding="utf-8") for p in (ROOT / folder).glob("*.*")} == made


def test_dashboards_and_alerts_use_metrics_that_exist() -> None:
    known = {sample.name for metric in REGISTRY.collect() for sample in metric.samples} | {
        name for metric in REGISTRY.collect() for name in (metric.name, f"{metric.name}_total", f"{metric.name}_bucket")
    }
    text = "".join(
        p.read_text(encoding="utf-8")
        for p in [*ROOT.glob("observability/grafana/dashboards/*.json"), ROOT / "observability/prometheus/alerts.yaml"]
    )
    used = set(re.findall(r"\bopsee_[a-z_]+", text))
    assert len(used) > 8
    assert used <= known


def test_the_example_setup_is_valid(rig: Rig, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSEE_DATABASE_URL", rig.dsn)
    cli.main(["admin", "bootstrap", "--github-id", "168807234", "--login", "Soham-o"])
    shutil.copytree(ROOT / "config/policies", tmp_path / "policies")
    text = (ROOT / "config/setup.example.yaml").read_text(encoding="utf-8")
    (tmp_path / "setup.yaml").write_text(text.replace("COMMIT_THAT_CALLERS_PIN", "a" * 40), encoding="utf-8")
    cli.main(["admin", "setup", str(tmp_path / "setup.yaml")])
    assert [r["n"] for r in rig.sql("SELECT count(*) AS n FROM service_environments")] == [6]
    # What it names exists in the GitOps repository.
    for service in yaml.safe_load((ROOT / "config/setup.example.yaml").read_text(encoding="utf-8"))["services"]:
        for environment, place in service["environments"].items():
            app = yaml.safe_load((ROOT / "repos/opsee-gitops" / place["gitops_path"]).read_text(encoding="utf-8"))
            assert (app["service"], app["environment"]) == (service["slug"], environment)
            assert str(app["nodePort"]) in place["health_url"]
            assert app["image"]["repository"] == service["image_repository"]


def test_compose_gives_each_part_only_its_own_secrets() -> None:
    services = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]
    assert "deployer_app" not in services["api"]["secrets"]  # the part that faces the browser cannot write to Git
    assert "owner_url" not in services["api"]["secrets"] + services["worker"]["secrets"]
    # The bot's token reaches only the short-lived import, which has no network; n8n then keeps it encrypted.
    assert [name for name, s in services.items() if "telegram_bot" in s.get("secrets", [])] == ["n8n-setup"]
    assert services["n8n-setup"]["network_mode"] == "none"
    assert services["n8n-setup"]["image"] == services["n8n"]["image"]
    for name, service in services.items():
        for port in service.get("ports", []):
            assert port.startswith("127.0.0.1:"), name
        if "image" in service and service["image"] != "opsee:local":
            assert re.search(r"@sha256:[0-9a-f]{64}$", service["image"]), name


def test_no_message_can_be_lost_in_a_ten_minute_pause_of_n8n() -> None:
    from opsee.config import Settings

    attempts = Settings().notification_attempts
    assert sum(min(5 * 2**n, 1200) for n in range(1, attempts)) > 600
