import asyncio

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from tests.conftest import (
    ADMIN_KEY,
    HTTP_TIMEOUT,
    TEST_DB_URL,
    TEST_REDIS_URL,
    GatewayHandle,
    LiveServer,
    auth,
    chat_body,
    create_key,
    usage_rows,
    write_providers_file,
)

pytestmark = pytest.mark.integration


async def test_graceful_shutdown_cancels_open_stream_and_flushes_usage(
    clean_stores, mock, tmp_path
):
    mock.set_behaviour(tokens_per_second=2, max_words=60)
    providers = write_providers_file(tmp_path / "providers.yaml", mock.url)
    settings = Settings(
        _env_file=None,
        database_url=TEST_DB_URL,
        redis_url=TEST_REDIS_URL,
        admin_key=ADMIN_KEY,
        providers_file=str(providers),
        log_level="WARNING",
    )
    app = create_app(settings)
    server = LiveServer(app, timeout_graceful_shutdown=1)
    server.start()
    try:
        gw = GatewayHandle(url=server.url, settings=settings)
        key = (await create_key(gw))["key"]
        async with (
            httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client,
            client.stream(
                "POST",
                f"{gw.url}/v1/chat/completions",
                json=chat_body(stream=True, max_tokens=60),
                headers=auth(key),
            ) as r,
        ):
            assert r.status_code == 200
            lines = r.aiter_lines()
            while not (await anext(lines)).startswith("data:"):
                pass
            server.server.should_exit = True
            await asyncio.to_thread(server.thread.join, 4)
            assert not server.thread.is_alive(), "server did not finish shutdown in time"
    finally:
        server.stop()

    rows = await usage_rows(1)
    assert len(rows) == 1
    assert rows[0]["status"] == "client_cancelled"
    assert app.state.usage.reserved == 0
