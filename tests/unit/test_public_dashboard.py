"""What scripts/public_dashboard.py sends to Grafana, and that it fits the Caddyfile."""

import json
from pathlib import Path

from scripts import public_dashboard as pd

ROOT = Path(__file__).resolve().parents[2]


def queries(dashboard: dict) -> str:
    return json.dumps([p.get("targets") for p in dashboard["panels"]])


def test_diablo_panels_are_left_out_when_it_is_not_installed():
    full, alone = pd.load_overview(with_diablo=True), pd.load_overview(with_diablo=False)
    assert "diablo_" in queries(full)
    assert "diablo" not in json.dumps(alone).lower()
    assert len(alone["panels"]) > 10


def test_only_prometheus_is_queried_so_no_log_line_can_become_public():
    for panel in pd.load_overview(with_diablo=True)["panels"]:
        for target in panel["targets"]:
            assert target["datasource"]["uid"] == "prometheus", panel["title"]


def test_the_caddyfile_opens_exactly_the_shared_address():
    caddyfile = (ROOT / "Caddyfile").read_text()
    assert f"/grafana/public-dashboards/{pd.ACCESS_TOKEN}" in caddyfile
    assert f"/grafana/api/public/dashboards/{pd.ACCESS_TOKEN}/panels/" in caddyfile
