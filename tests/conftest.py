import asyncio
import os
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import httpx
import pytest
import redis
import uvicorn
from fastapi import FastAPI

from app.config import Settings
from app.main import create_app
from mock_provider.app import create_mock_app

ADMIN_KEY = "test-admin-key-long-enough-for-the-minimum"
PG_SERVER = os.environ.get("TEST_PG_SERVER", "gateway:gateway@localhost:5433")
PG_ADMIN_URL = f"postgresql://{PG_SERVER}/postgres"
TEST_DB = os.environ.get("TEST_DB", "gateway_test")
TEST_DB_URL = f"postgresql://{PG_SERVER}/{TEST_DB}"
TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6380/15")
HTTP_TIMEOUT = 15
HINT = "run `docker compose up -d postgres redis` and try again"


class LiveServer:
    def __init__(self, app, **options):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        config = uvicorn.Config(app, log_level="warning", lifespan="on", **options)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(
            target=lambda: self.server.run(sockets=[self.sock]), daemon=True
        )

    def start(self) -> None:
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            if not self.thread.is_alive():
                raise RuntimeError("server thread stopped during startup")
            if time.monotonic() > deadline:
                raise RuntimeError("server did not start")
            time.sleep(0.02)

    def stop(self) -> None:
        self.server.should_exit = True
        if self.thread.ident is not None:
            self.thread.join(timeout=5)
        self.sock.close()


class MockHandle:
    def __init__(self, server: LiveServer):
        self.server = server
        self.url = server.url

    def set_behaviour(self, **changes) -> None:
        r = httpx.post(f"{self.url}/_mock/behaviour", json=changes, timeout=HTTP_TIMEOUT)
        r.raise_for_status()

    def stats(self) -> dict:
        r = httpx.get(f"{self.url}/_mock/stats", timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json()

    def reset(self) -> None:
        httpx.post(f"{self.url}/_mock/reset", timeout=HTTP_TIMEOUT).raise_for_status()


@dataclass
class GatewayHandle:
    url: str
    settings: Settings
    app: FastAPI | None = None
    stop: Callable[[], None] | None = None


@pytest.fixture(scope="session")
def infra() -> None:
    client = redis.Redis.from_url(TEST_REDIS_URL, socket_connect_timeout=2)
    try:
        client.ping()
    except Exception as exc:
        pytest.fail(f"Redis is not reachable at {TEST_REDIS_URL} ({exc}); {HINT}", pytrace=False)
    finally:
        client.close()

    async def prepare() -> None:
        conn = await asyncpg.connect(PG_ADMIN_URL, timeout=3)
        try:
            exists = await conn.fetchval("select 1 from pg_database where datname=$1", TEST_DB)
            if not exists:
                await conn.execute(f'create database "{TEST_DB}"')
        finally:
            await conn.close()

    try:
        asyncio.run(prepare())
    except Exception as exc:
        pytest.fail(f"Postgres is not reachable at {PG_ADMIN_URL} ({exc}); {HINT}", pytrace=False)


@pytest.fixture
def clean_stores(infra):
    client = redis.Redis.from_url(TEST_REDIS_URL)
    client.flushdb()

    async def truncate() -> None:
        conn = await asyncpg.connect(TEST_DB_URL)
        try:
            tables = await conn.fetch(
                "select tablename from pg_tables where schemaname='public' "
                "and tablename <> 'schema_migrations'"
            )
            if tables:
                names = ", ".join(t["tablename"] for t in tables)
                await conn.execute(f"truncate {names} restart identity cascade")
        finally:
            await conn.close()

    asyncio.run(truncate())
    yield
    client.close()


@pytest.fixture
def start_mocks():
    servers: list[LiveServer] = []

    def start(count: int = 1) -> list[MockHandle]:
        handles = []
        for _ in range(count):
            server = LiveServer(create_mock_app())
            servers.append(server)
            server.start()
            handles.append(MockHandle(server))
        return handles

    yield start
    for server in servers:
        server.stop()


@pytest.fixture
def mock(start_mocks) -> MockHandle:
    return start_mocks(1)[0]


def write_providers_file(path: Path, mock_urls: str | list[str]) -> Path:
    urls = [mock_urls] if isinstance(mock_urls, str) else mock_urls
    names = ["mock"] + [f"mock{i}" for i in range(1, len(urls))]
    providers = "".join(
        f"  {name}:\n    base_url: {url}/v1\n    health_url: {url}/health\n"
        "    first_token_timeout_s: 2\n    timeout_s: 2\n"
        for name, url in zip(names, urls, strict=True)
    )
    targets = ", ".join(f"{{provider: {name}, model: mock-1}}" for name in names)
    path.write_text(f"providers:\n{providers}aliases:\n  mock: [{targets}]\n")
    return path


@pytest.fixture
def make_gateway(infra, clean_stores, tmp_path):
    servers: list[LiveServer] = []

    def make(mock_url: str | list[str], **overrides) -> GatewayHandle:
        providers = write_providers_file(tmp_path / f"providers-{len(servers)}.yaml", mock_url)
        values = {
            "database_url": TEST_DB_URL,
            "redis_url": TEST_REDIS_URL,
            "admin_key": ADMIN_KEY,
            "providers_file": str(providers),
            "log_level": "WARNING",
        } | overrides
        settings = Settings(_env_file=None, **values)
        app = create_app(settings)
        server = LiveServer(app, proxy_headers=False)
        servers.append(server)
        server.start()
        return GatewayHandle(url=server.url, settings=settings, app=app, stop=server.stop)

    yield make
    for server in servers:
        server.stop()


@pytest.fixture
def gateway(make_gateway, mock) -> GatewayHandle:
    return make_gateway(mock.url)


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


async def create_key(gw: GatewayHandle, **limits) -> dict:
    body = {
        "name": "test",
        "rpm_limit": 1000,
        "tpm_limit": 1_000_000,
        "daily_tokens": 10_000_000,
    } | limits
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.post(f"{gw.url}/admin/keys", json=body, headers={"X-Admin-Key": ADMIN_KEY})
    assert r.status_code == 201, r.text
    return r.json()


async def usage_rows(count: int, timeout: float = 5, **where) -> list[dict]:
    """Wait until at least `count` usage rows match, then return them oldest first."""
    clause = " and ".join(f"{name} = ${i}" for i, name in enumerate(where, start=1)) or "true"
    deadline = time.monotonic() + timeout
    while True:
        conn = await asyncpg.connect(TEST_DB_URL)
        try:
            rows = await conn.fetch(
                f"select * from usage_records where {clause} order by id", *where.values()
            )
        finally:
            await conn.close()
        if len(rows) >= count or time.monotonic() > deadline:
            return [dict(r) for r in rows]
        await asyncio.sleep(0.05)


def chat_body(**fields) -> dict:
    return {"model": "mock", "messages": [{"role": "user", "content": "hello there"}]} | fields


async def post(gw: GatewayHandle, key: str, body: dict | None = None, headers=None):
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        return await client.post(
            f"{gw.url}/v1/chat/completions",
            json=body or chat_body(),
            headers=auth(key) | (headers or {}),
        )


def write_providers_with(path: Path, urls: list[str], **provider_fields) -> str:
    """Like write_providers_file, but every provider also gets `provider_fields`."""
    extra = "".join(f"    {name}: {value}\n" for name, value in provider_fields.items())
    names = ["mock"] + [f"mock{i}" for i in range(1, len(urls))]
    providers = "".join(
        f"  {name}:\n    base_url: {url}/v1\n    health_url: {url}/health\n"
        f"    first_token_timeout_s: 2\n{extra}"
        for name, url in zip(names, urls, strict=True)
    )
    targets = ", ".join(f"{{provider: {name}, model: mock-1}}" for name in names)
    path.write_text(f"providers:\n{providers}aliases:\n  mock: [{targets}]\n")
    return str(path)


@pytest.fixture
def start_upstream():
    """Start a small FastAPI app as a fake provider and return its base url."""
    servers: list[LiveServer] = []

    def start(app) -> str:
        server = LiveServer(app)
        servers.append(server)
        server.start()
        return server.url

    yield start
    for server in servers:
        server.stop()


async def stream_lines(gw: GatewayHandle, key: str, **fields) -> tuple[httpx.Headers, list[str]]:
    """Read a whole streamed answer; returns the response headers and the non-empty lines."""
    async with (
        httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client,
        client.stream(
            "POST",
            f"{gw.url}/v1/chat/completions",
            json=chat_body(stream=True, **fields),
            headers=auth(key),
        ) as r,
    ):
        return r.headers, [line async for line in r.aiter_lines() if line]
