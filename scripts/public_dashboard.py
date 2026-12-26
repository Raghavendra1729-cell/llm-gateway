#!/usr/bin/env python3
"""Puts monitoring/grafana/public/overview.json into Grafana and shares it with everyone.

    GRAFANA_ADMIN_PASSWORD=... scripts/public_dashboard.py [--without-diablo]

deploy.sh runs it after every deploy with monitoring on. Running it again changes nothing. It uses
only the standard library, because it runs on the VM itself. The password is read from the
environment and never printed. The address of the shared page is ACCESS_TOKEN below: it is not a
secret, and the Caddyfile lets only this one through.
"""

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ACCESS_TOKEN = "3bf68bd36ee8427c41bc405386b0476a"
SHARE_UID = "overview-public"
OVERVIEW = Path(__file__).resolve().parent.parent / "monitoring/grafana/public/overview.json"
# Panel ids from here on are about Diablo. They are left out when it is not installed.
FIRST_DIABLO_PANEL = 100
WAIT_SECONDS = 120

BASE = f"http://127.0.0.1:{os.environ.get('GRAFANA_PORT') or 3001}/grafana"


def call(method: str, path: str, body: dict | None = None) -> dict:
    login = f"admin:{os.environ['GRAFANA_ADMIN_PASSWORD']}".encode()
    request = urllib.request.Request(
        BASE + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": "Basic " + base64.b64encode(login).decode(),
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def wait_for_grafana() -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            call("GET", "/api/org")
            return
        except urllib.error.HTTPError as error:
            if error.code < 500:
                raise
        except (OSError, ValueError):
            pass
        if time.monotonic() > deadline:
            raise TimeoutError(f"Grafana did not answer within {WAIT_SECONDS} s")
        time.sleep(2)


def load_overview(with_diablo: bool) -> dict:
    dashboard = json.loads(OVERVIEW.read_text())
    if not with_diablo:
        dashboard["panels"] = [p for p in dashboard["panels"] if p["id"] < FIRST_DIABLO_PANEL]
    return dashboard


def share(dashboard_uid: str) -> None:
    path = f"/api/dashboards/uid/{dashboard_uid}/public-dashboards"
    settings = {"isEnabled": True, "timeSelectionEnabled": False, "annotationsEnabled": False}
    try:
        current = call("GET", path)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        current = None
    if current and current["accessToken"] != ACCESS_TOKEN:
        call("DELETE", f"{path}/{current['uid']}")
        current = None
    if current:
        call("PATCH", f"{path}/{current['uid']}", settings)
    else:
        call("POST", path, settings | {"uid": SHARE_UID, "accessToken": ACCESS_TOKEN})


def main() -> int:
    if not os.environ.get("GRAFANA_ADMIN_PASSWORD"):
        print("public dashboard: set GRAFANA_ADMIN_PASSWORD", file=sys.stderr)
        return 1
    try:
        wait_for_grafana()
        dashboard = load_overview(with_diablo="--without-diablo" not in sys.argv[1:])
        call("POST", "/api/dashboards/db", {"dashboard": dashboard, "overwrite": True})
        share(dashboard["uid"])
    except urllib.error.HTTPError as error:
        hint = (
            " (is GRAFANA_ADMIN_PASSWORD the one Grafana was first started with?)"
            if error.code == 401
            else ""
        )
        print(f"public dashboard: Grafana answered {error.code}{hint}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"public dashboard: {error}", file=sys.stderr)
        return 1
    print(f"public dashboard: shared at /grafana/public-dashboards/{ACCESS_TOKEN}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
