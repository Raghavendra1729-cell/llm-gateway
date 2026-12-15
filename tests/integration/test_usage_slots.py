import asyncio

import httpx
import pytest

from tests.conftest import HTTP_TIMEOUT, auth, chat_body, create_key, post, usage_rows

pytestmark = pytest.mark.integration


async def slots_held(gw) -> float:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        text = (await client.get(f"{gw.url}/metrics")).text
    line = next(x for x in text.splitlines() if x.startswith("gateway_usage_slots_held "))
    return float(line.split()[1])


async def assert_no_slots_held(gw) -> None:
    for _ in range(40):
        if await slots_held(gw) == 0:
            return
        await asyncio.sleep(0.05)
    assert await slots_held(gw) == 0


async def leave_stream_after_two_events(gw, key: str) -> None:
    async with (
        httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client,
        client.stream(
            "POST",
            f"{gw.url}/v1/chat/completions",
            json=chat_body(stream=True, max_tokens=60),
            headers=auth(key),
        ) as r,
    ):
        seen = 0
        async for line in r.aiter_lines():
            seen += line.startswith("data:")
            if seen == 2:
                break


async def leave_before_the_answer(gw, key: str) -> None:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        with pytest.raises(httpx.ReadTimeout):
            await client.post(
                f"{gw.url}/v1/chat/completions", json=chat_body(), headers=auth(key), timeout=0.3
            )


async def test_every_way_a_request_ends_gives_its_slot_back(mock, make_gateway):
    gw = make_gateway(mock.url)
    key = (await create_key(gw))["key"]
    assert (await post(gw, key, chat_body(max_tokens=4))).status_code == 200
    assert (await post(gw, key, chat_body(stream=True))).status_code == 200
    await assert_no_slots_held(gw)

    mock.set_behaviour(error_rate=1, error_status=400)
    assert (await post(gw, key)).status_code == 400
    mock.set_behaviour(error_status=500)
    assert (await post(gw, key)).status_code >= 500
    await assert_no_slots_held(gw)

    mock.set_behaviour(error_rate=0, tokens_per_second=20)
    await leave_stream_after_two_events(gw, key)
    mock.set_behaviour(tokens_per_second=0, latency_ms=3000)
    await leave_before_the_answer(gw, key)
    await assert_no_slots_held(gw)

    limited = (await create_key(gw, rpm_limit=1))["key"]
    mock.set_behaviour(latency_ms=0)
    assert (await post(gw, limited)).status_code == 200
    assert (await post(gw, limited)).status_code == 429
    await assert_no_slots_held(gw)
    assert len(await usage_rows(7)) == 7


async def test_clients_leaving_many_times_do_not_use_up_the_backlog(mock, make_gateway):
    gw = make_gateway(mock.url, usage_buffer_max=3)
    key = (await create_key(gw))["key"]
    for _ in range(5):
        mock.set_behaviour(tokens_per_second=20, latency_ms=0)
        await leave_stream_after_two_events(gw, key)
        mock.set_behaviour(tokens_per_second=0, latency_ms=3000)
        await leave_before_the_answer(gw, key)
    await assert_no_slots_held(gw)
    mock.set_behaviour(latency_ms=0)
    assert (await post(gw, key)).status_code == 200
