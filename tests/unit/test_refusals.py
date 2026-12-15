import asyncio
from datetime import UTC, datetime

import pytest

from app.services.refusals import Refusals

NOON = datetime(2026, 12, 14, 12, 0, 30, tzinfo=UTC)


class FakePool:
    def __init__(self):
        self.fail = True
        self.written = []

    async def execute(self, sql, minutes, key_ids, statuses, counts):
        if self.fail:
            raise OSError("db down")
        self.written.append((key_ids, statuses, counts))


async def test_counts_other_codes_are_ignored():
    refusals = Refusals(FakePool(), now=lambda: NOON)
    refusals.count("k", "invalid_request")
    refusals.count("k", "rate_limit_exceeded")
    refusals.count("k", "rate_limit_exceeded")
    assert list(refusals.counts.values()) == [2]


async def test_failed_flush_keeps_the_counts_for_the_next_one():
    pool = FakePool()
    refusals = Refusals(pool, now=lambda: NOON)
    refusals.count("k", "budget_exceeded")
    await refusals.flush()
    refusals.count("k", "budget_exceeded")
    pool.fail = False
    await refusals.flush()
    assert pool.written == [(["k"], ["budget_exceeded"], [2])]
    assert refusals.counts == {}


class HangingPool:
    async def execute(self, *args):
        await asyncio.Event().wait()


async def test_flush_cancelled_mid_write_keeps_the_counts():
    refusals = Refusals(HangingPool(), now=lambda: NOON)
    refusals.count("k", "usage_backlog_full")
    flushing = asyncio.create_task(refusals.flush())
    await asyncio.sleep(0)
    flushing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await flushing
    assert list(refusals.counts.values()) == [1]
