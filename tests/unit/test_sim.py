from pathlib import Path

import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.sim import sim_app


def make_client(client: tuple[str, int]) -> TestClient:
    app = FastAPI()
    app.mount("/sim", sim_app())
    return TestClient(app, client=client)


def test_the_sim_provider_answers_only_this_machine():
    local = make_client(("127.0.0.1", 5000)).get("/sim/health")
    assert local.status_code == 200
    outside = make_client(("203.0.113.9", 5000))
    assert outside.get("/sim/health").status_code == 404
    assert outside.post("/sim/v1/chat/completions", json={}).status_code == 404
    forged = outside.get("/sim/health", headers={"X-Forwarded-For": "127.0.0.1"})
    assert forged.status_code == 404


def test_the_buttons_get_their_answer_from_the_second_provider_at_the_latest(monkeypatch):
    """Even in a run of bad luck, when every model that can fail does fail."""
    monkeypatch.setattr("mock_provider.app.random.random", lambda: 0.0)
    monkeypatch.setattr("mock_provider.app.random.uniform", lambda low, high: 0)
    sim = make_client(("127.0.0.1", 5000))
    for config in ("providers.yaml", "providers.prod.yaml"):
        aliases = yaml.safe_load(Path(config).read_text())["aliases"]
        for name in ("demo-fast", "demo-failover"):
            bodies = [{"model": target["model"], "messages": []} for target in aliases[name]]
            answers = [sim.post("/sim/v1/chat/completions", json=body) for body in bodies]
            assert [answer.status_code for answer in answers] == [503, 200]
