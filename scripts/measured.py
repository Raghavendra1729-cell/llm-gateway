"""Copies the measured numbers of the public page out of the load test result files.

    python -m scripts.measured

The files are named here on purpose, so a new run changes the page only when I say so.
tests/unit/test_measured.py fails when the page and the files do not agree.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "loadtest" / "results"
PAGE_DATA = ROOT / "admin-ui" / "src" / "data" / "measured.json"

# Requests per second, and the run that measured this step.
LOAD = {200: "20261215-054923", 300: "20261215-054923", 400: "20261215-083308"}
OVERLOAD = (500, "20261215-083308")
KILLED = "failure-20261215-055137"
HANG_BEFORE = "failure-100rps-20261226-e71d334"
HANG_AFTER = "failure-100rps-20261226-final"
# The one number without a result file: docs/DEPLOYMENT.md, "What I ran".
ROLLBACK_S = 21


def lines(name: str) -> list[dict]:
    return [json.loads(line) for line in (RESULTS / f"{name}.jsonl").read_text().splitlines()]


def answers(clients: dict) -> dict:
    return {"sent": clients["requests"], "answered": clients["status"]["200"]}


def load_step(rate: int, name: str) -> dict:
    found = {line["target"]: line for line in lines(name) if line["rate"] == rate}
    return {
        "rate": rate,
        **answers(found["gateway"]),
        "direct_p50_ms": found["direct"]["p50_ms"],
        "gateway_p50_ms": found["gateway"]["p50_ms"],
    }


def failure(run: str, name: str) -> dict:
    """What the clients saw in one failure run."""
    (clients,) = [line["clients"] for line in lines(name) if line["run"] == run]
    return clients


def collect() -> dict:
    before = failure("provider_hang", HANG_BEFORE)
    after = failure("provider_hang", HANG_AFTER)
    return {
        "load": [load_step(rate, name) for rate, name in LOAD.items()],
        "overload": load_step(*OVERLOAD),
        "killed": answers(failure("provider_killed", KILLED)),
        "hang": {
            "rate": after["rate"],
            "before_p50_ms": before["p50_ms"],
            "after_p50_ms": after["p50_ms"],
        },
        "rollback_s": ROLLBACK_S,
    }


if __name__ == "__main__":
    PAGE_DATA.write_text(json.dumps(collect(), indent=2) + "\n")
    print(f"wrote {PAGE_DATA.relative_to(ROOT)}")
