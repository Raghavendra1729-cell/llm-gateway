import os
from collections.abc import Iterable
from contextlib import AbstractAsyncContextManager

import httpx

from app.config import ProviderConfig, Target

HEALTH_TIMEOUT_S = 2
# Per provider. A request that cannot get a connection within the wait moves to the next provider.
MAX_CONNECTIONS = 500
POOL_WAIT_S = 1
# httpcore polls every idle connection on each request, so hundreds cost more than they save.
MAX_IDLE = 50
# Long enough that a caller with a request every few seconds skips the TLS handshake.
KEEPALIVE_S = 30


def _origin(config: ProviderConfig) -> str:
    url = httpx.URL(config.base_url)
    return f"{url.scheme}://{url.netloc.decode()}"


def create_http_client(providers: Iterable[ProviderConfig]) -> httpx.AsyncClient:
    """One client, but a connection pool per provider address. With a shared pool a provider that
    hangs takes every connection, and the healthy one behind it times out waiting for its own."""
    limits = httpx.Limits(
        max_connections=MAX_CONNECTIONS,
        max_keepalive_connections=MAX_IDLE,
        keepalive_expiry=KEEPALIVE_S,
    )
    pools = {_origin(p): httpx.AsyncHTTPTransport(limits=limits) for p in providers}
    return httpx.AsyncClient(timeout=httpx.Timeout(10, connect=3), limits=limits, mounts=pools)


def upstream_headers(target: Target, request_id: str) -> dict[str, str]:
    headers = dict(target.config.headers)
    token = os.environ.get(target.config.api_key_env or "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    headers["X-Request-Id"] = request_id
    return headers


def _timeout(target: Target) -> httpx.Timeout:
    return httpx.Timeout(connect=3, read=target.config.timeout_s, write=10, pool=POOL_WAIT_S)


def _url(target: Target) -> str:
    return target.config.base_url.rstrip("/") + "/chat/completions"


async def post_json(
    client: httpx.AsyncClient, target: Target, body: dict, request_id: str
) -> httpx.Response:
    return await client.post(
        _url(target),
        json=body,
        headers=upstream_headers(target, request_id),
        timeout=_timeout(target),
    )


async def ping(client: httpx.AsyncClient, target: Target) -> bool:
    response = await client.get(
        target.config.health_url or "",
        headers=target.config.headers,
        timeout=HEALTH_TIMEOUT_S,
    )
    return response.is_success


def open_stream(
    client: httpx.AsyncClient, target: Target, body: dict, request_id: str
) -> AbstractAsyncContextManager[httpx.Response]:
    return client.stream(
        "POST",
        _url(target),
        json=body,
        headers=upstream_headers(target, request_id),
        timeout=_timeout(target),
    )
