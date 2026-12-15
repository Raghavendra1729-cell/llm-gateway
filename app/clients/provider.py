import os
from contextlib import AbstractAsyncContextManager

import httpx

from app.config import Target

HEALTH_TIMEOUT_S = 2


def create_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(10, connect=3),
        limits=httpx.Limits(max_connections=500, max_keepalive_connections=50),
    )


def upstream_headers(target: Target, request_id: str) -> dict[str, str]:
    headers = dict(target.config.headers)
    token = os.environ.get(target.config.api_key_env or "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    headers["X-Request-Id"] = request_id
    return headers


def _timeout(target: Target) -> httpx.Timeout:
    return httpx.Timeout(connect=3, read=target.config.timeout_s, write=10, pool=5)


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
