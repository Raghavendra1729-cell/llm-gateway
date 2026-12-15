import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.clients.redis import RedisGuard
from app.config import Settings
from app.main import log_admin_mode, mount_dashboard
from app.middleware import SecurityHeadersMiddleware
from app.services.limiter import Limiter


class ScriptRedis:
    def __init__(self, script):
        self.script = script

    def register_script(self, lua):
        return self.script


def refused() -> RedisConnectionError:
    error = RedisConnectionError("refused")
    error.__cause__ = ConnectionRefusedError()
    return error


@pytest.mark.parametrize("error", [refused, lambda: RedisTimeoutError("slow")])
async def test_attempts_fall_back_to_a_local_bucket_when_redis_fails(error):
    async def script(keys, args):
        raise error()

    limiter = Limiter(ScriptRedis(script), pool=None, guard=RedisGuard(5), fallback_rpm=10)
    for _ in range(3):
        assert await limiter.attempt("rl:admin:1.2.3.4", 3, 1, cost=0) == 0
        assert await limiter.attempt("rl:admin:1.2.3.4", 3, 1, cost=1) == 0
    wait = await limiter.attempt("rl:admin:1.2.3.4", 3, 1, cost=0)
    assert 1 <= wait <= 60
    assert await limiter.attempt("rl:admin:5.6.7.8", 3, 1, cost=0) == 0


async def test_asking_does_not_use_up_attempts():
    async def script(keys, args):
        raise refused()

    limiter = Limiter(ScriptRedis(script), pool=None, guard=RedisGuard(5), fallback_rpm=10)
    for _ in range(20):
        assert await limiter.attempt("rl:admin:a", 2, 1, cost=0) == 0


def headers_for(tmp_path, path: str):
    (tmp_path / "index.html").write_text("<html>app shell</html>")
    app = FastAPI()

    @app.get("/admin/thing")
    async def thing() -> dict:
        return {}

    @app.get("/v1/status")
    async def status() -> dict:
        return {}

    mount_dashboard(app, tmp_path)
    app.add_middleware(SecurityHeadersMiddleware)
    return TestClient(app).get(path).headers


def test_admin_json_is_never_cached(tmp_path):
    headers = headers_for(tmp_path, "/admin/thing")
    assert headers["cache-control"] == "no-store"
    assert headers["x-content-type-options"] == "nosniff"
    assert "x-frame-options" not in headers


def test_dashboard_cannot_be_framed(tmp_path):
    headers = headers_for(tmp_path, "/dashboard/keys")
    assert headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert "script-src" not in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"


def test_public_routes_get_only_the_plain_headers(tmp_path):
    headers = headers_for(tmp_path, "/v1/status")
    assert headers["x-content-type-options"] == "nosniff"
    assert "cache-control" not in headers and "x-frame-options" not in headers


@pytest.mark.parametrize(
    ("admin_key", "level", "words"),
    [
        ("", logging.WARNING, "admin API off"),
        ("short", logging.WARNING, "admin API off"),
        ("k" * 32, logging.INFO, "admin API on"),
    ],
)
def test_startup_says_whether_the_admin_api_is_on(caplog, admin_key, level, words):
    with caplog.at_level(logging.INFO, logger="app.main"):
        log_admin_mode(Settings(_env_file=None, admin_key=admin_key))
    assert [(r.levelno, words in r.getMessage()) for r in caplog.records] == [(level, True)]
