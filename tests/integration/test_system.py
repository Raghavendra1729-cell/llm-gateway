import re

import httpx
import pytest
from fastapi import FastAPI

from app.errors import install_error_handlers
from app.middleware import RequestContextMiddleware
from tests.conftest import LiveServer

pytestmark = pytest.mark.integration


def test_health(gateway):
    r = httpx.get(f"{gateway.url}/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_ready_when_redis_and_postgres_are_up(gateway):
    r = httpx.get(f"{gateway.url}/ready")
    assert r.status_code == 200


def test_ready_reports_failed_dependency(make_gateway, mock):
    dead = make_gateway(mock.url, redis_url="redis://127.0.0.1:1/0")
    r = httpx.get(f"{dead.url}/ready")
    assert r.status_code == 503
    assert r.json()["failed"] == ["redis"]


def test_request_id_is_echoed(gateway):
    r = httpx.get(f"{gateway.url}/health", headers={"X-Request-Id": "client-id-1"})
    assert r.headers["x-request-id"] == "client-id-1"


def test_request_id_is_generated(gateway):
    r = httpx.get(f"{gateway.url}/health")
    assert re.fullmatch(r"req_[0-9a-f]{12}", r.headers["x-request-id"])


@pytest.mark.parametrize("bad", ["has space", "semi;colon", "x" * 65, "caf\u00e9"])
def test_bad_request_id_is_replaced(gateway, bad):
    r = httpx.get(f"{gateway.url}/health", headers={"X-Request-Id": bad.encode("latin-1")})
    assert re.fullmatch(r"req_[0-9a-f]{12}", r.headers["x-request-id"])


def test_unhandled_exception_gives_json_500_with_request_id():
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware, max_body_bytes=1000)
    install_error_handlers(app)

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret detail")

    server = LiveServer(app)
    server.start()
    try:
        r = httpx.get(f"{server.url}/boom", headers={"X-Request-Id": "boom-1"})
    finally:
        server.stop()
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal_error"
    assert "secret detail" not in r.text
    assert r.headers["x-request-id"] == "boom-1"


def test_oversized_content_length_gets_413(make_gateway, mock):
    gw = make_gateway(mock.url, max_body_bytes=100)
    r = httpx.post(f"{gw.url}/health", content=b"x" * 500)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "request_too_large"
    assert "x-request-id" in r.headers


def test_unknown_route_uses_error_shape(gateway):
    r = httpx.get(f"{gateway.url}/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_wrong_method_is_method_not_allowed(gateway):
    r = httpx.post(f"{gateway.url}/health")
    assert r.status_code == 405
    assert r.json()["error"]["code"] == "method_not_allowed"


def test_status_version_defaults_to_dev(gateway):
    assert httpx.get(f"{gateway.url}/v1/status").json()["version"] == "dev"


def test_status_and_metrics_show_the_build_version(make_gateway, mock):
    gw = make_gateway(mock.url, git_sha="abc1234")
    assert httpx.get(f"{gw.url}/v1/status").json()["version"] == "abc1234"
    metrics = httpx.get(f"{gw.url}/metrics").text
    assert 'gateway_build_info{version="abc1234"} 1.0' in metrics
    assert 'version="dev"' not in metrics
