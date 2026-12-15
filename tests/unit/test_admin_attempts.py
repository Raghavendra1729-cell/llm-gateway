import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.clients.redis import RedisGuard
from app.config import Settings
from app.main import log_access_settings, mount_dashboard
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
    assert [await limiter.attempt("rl:admin:1.2.3.4", 3, 1) for _ in range(3)] == [0, 0, 0]
    wait = await limiter.attempt("rl:admin:1.2.3.4", 3, 1)
    assert 1 <= wait <= 60
    assert await limiter.attempt("rl:admin:5.6.7.8", 3, 1) == 0
    assert await limiter.attempt("rl:admin:1.2.3.4", 3, 1, cost=-1) == 0
    assert await limiter.attempt("rl:admin:1.2.3.4", 3, 1) == 0


async def test_giving_back_never_goes_above_the_capacity():
    async def script(keys, args):
        raise refused()

    limiter = Limiter(ScriptRedis(script), pool=None, guard=RedisGuard(5), fallback_rpm=10)
    for _ in range(5):
        await limiter.attempt("rl:admin:a", 2, 1, cost=-1)
    assert [await limiter.attempt("rl:admin:a", 2, 1) for _ in range(2)] == [0, 0]
    assert await limiter.attempt("rl:admin:a", 2, 1) > 0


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


def test_dashboard_page_is_revalidated_but_its_hashed_assets_are_not(tmp_path):
    assert headers_for(tmp_path, "/dashboard/keys")["cache-control"] == "no-cache"
    assert headers_for(tmp_path, "/dashboard/")["cache-control"] == "no-cache"
    assert "cache-control" not in headers_for(tmp_path, "/dashboard/assets/index-abc.js")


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
        log_access_settings(Settings(_env_file=None, admin_key=admin_key, metrics_token="m"))
    assert [(r.levelno, words in r.getMessage()) for r in caplog.records] == [(level, True)]


def test_startup_warns_when_metrics_are_open(caplog):
    with caplog.at_level(logging.INFO, logger="app.main"):
        log_access_settings(Settings(_env_file=None, admin_key="k" * 32))
    assert any("/metrics is open" in r.getMessage() for r in caplog.records)


class BrokenDb:
    async def fetch(self, *args):
        raise OSError("postgres is down")


async def test_provider_controls_answer_while_postgres_is_down():
    from types import SimpleNamespace

    from app.api.admin import provider_out
    from app.config import ProviderConfig, ProvidersConfig
    from app.services.metrics import Metrics
    from app.services.status import ProviderStatus

    config = ProvidersConfig(providers={"p": ProviderConfig(base_url="http://p")}, aliases={})
    status = ProviderStatus(config, failures=2, window_s=30, cooldown_s=5, metrics=Metrics())
    state = SimpleNamespace(provider_status=status, db=BrokenDb())
    out = await provider_out(SimpleNamespace(app=SimpleNamespace(state=state)), "p")
    assert out["name"] == "p" and out["events"] == [] and out["events_unavailable"] is True
