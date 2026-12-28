from types import SimpleNamespace

import asyncpg
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import public
from app.errors import install_error_handlers
from app.services.ttl_cache import TTLCache


class BrokenPool:
    async def fetchrow(self, *args):
        raise asyncpg.InterfaceError("pool is closed")

    acquire = fetch = fetchval = fetchrow


def test_a_database_error_is_a_clean_503():
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(public.router)
    app.state.db = BrokenPool()
    app.state.settings = SimpleNamespace(demo_key="gw_test")
    app.state.public_cache = TTLCache()
    app.state.demo_run = None
    r = TestClient(app).get("/public/page")
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "stats_unavailable"
