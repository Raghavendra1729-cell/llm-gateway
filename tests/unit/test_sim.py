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
