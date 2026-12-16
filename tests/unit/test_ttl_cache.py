import asyncio

import pytest

from app.services.ttl_cache import TTLCache


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


async def test_loads_once_until_the_answer_expires():
    clock = Clock()
    cache = TTLCache(ttl_s=5, clock=clock)
    calls = []

    async def load():
        calls.append(1)
        return len(calls)

    assert await cache.get("a", load) == 1
    clock.now = 4.9
    assert await cache.get("a", load) == 1
    clock.now = 5.1
    assert await cache.get("a", load) == 2


async def test_parallel_misses_share_one_load():
    cache = TTLCache()
    calls = []

    async def load():
        calls.append(1)
        await asyncio.sleep(0.05)
        return "answer"

    assert await asyncio.gather(*(cache.get("a", load) for _ in range(10))) == ["answer"] * 10
    assert len(calls) == 1
    assert cache.locks == {}


async def test_failed_loads_are_not_kept():
    cache = TTLCache()

    async def broken():
        raise OSError("down")

    with pytest.raises(OSError):
        await cache.get("a", broken)

    async def fine():
        return 1

    assert await cache.get("a", fine) == 1


async def test_stays_within_max_entries():
    cache = TTLCache(max_entries=3)

    async def load():
        return 1

    for i in range(10):
        await cache.get(str(i), load)
    assert list(cache.entries) == ["7", "8", "9"]


async def test_one_call_can_use_its_own_ttl():
    clock = Clock()
    cache = TTLCache(ttl_s=5, clock=clock)
    calls = []

    async def load():
        calls.append(1)
        return len(calls)

    await cache.get("a", load, ttl_s=20)
    clock.now = 19
    assert await cache.get("a", load, ttl_s=20) == 1
    clock.now = 21
    assert await cache.get("a", load, ttl_s=20) == 2
