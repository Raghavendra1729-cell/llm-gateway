import asyncio

import asyncpg
import pytest

from app.errors import GatewayError
from app.repositories import usage as usage_repo
from app.repositories.usage import UsageRow
from app.services import usage
from app.services.metrics import Metrics
from app.services.usage import UsageWriter


def a_row(request_id: str) -> UsageRow:
    return UsageRow(request_id, "c", "k", "mock", "mock", "m", 1, 1, False, "ok", 0, 1, 2, 1)


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    async def instant(delay):
        return None

    monkeypatch.setattr(usage.asyncio, "sleep", instant)


async def test_transient_errors_are_retried_until_the_batch_is_written(monkeypatch):
    written, attempts = [], []

    async def insert(pool, rows):
        attempts.append(1)
        if len(attempts) < 3:
            raise ConnectionError("connection lost")
        written.extend(row.request_id for row in rows)

    monkeypatch.setattr(usage_repo, "insert_rows", insert)
    await UsageWriter(None, 10)._write([a_row("a"), a_row("b")])
    assert len(attempts) == 3 and written == ["a", "b"]


async def test_data_error_drops_only_the_bad_row(monkeypatch):
    written = []

    async def insert(pool, rows):
        if any(row.request_id == "bad" for row in rows):
            raise asyncpg.DataError("bad value")
        written.extend(row.request_id for row in rows)

    monkeypatch.setattr(usage_repo, "insert_rows", insert)
    await UsageWriter(None, 10)._write([a_row("a"), a_row("bad"), a_row("b")])
    assert written == ["a", "b"]


async def test_error_that_waiting_cannot_fix_is_not_retried_and_drops_only_that_row(monkeypatch):
    written, metrics = [], Metrics()

    async def insert(pool, rows):
        if any(row.request_id == "bad" for row in rows):
            raise TypeError("cannot encode this row")
        written.extend(row.request_id for row in rows)

    async def no_retry(delay):
        raise AssertionError("retried an error that is not a database error")

    monkeypatch.setattr(usage_repo, "insert_rows", insert)
    monkeypatch.setattr(usage.asyncio, "sleep", no_retry)
    await UsageWriter(None, 10, metrics)._write([a_row("a"), a_row("bad"), a_row("b")])
    assert written == ["a", "b"]
    assert metrics.usage_rows_dropped._value.get() == 1


async def test_dropped_data_error_rows_are_counted(monkeypatch):
    metrics = Metrics()

    async def insert(pool, rows):
        raise asyncpg.DataError("bad value")

    monkeypatch.setattr(usage_repo, "insert_rows", insert)
    await UsageWriter(None, 10, metrics)._write([a_row("a"), a_row("b")])
    assert metrics.usage_rows_dropped._value.get() == 2


async def test_writer_keeps_running_after_a_batch_fails_for_good(monkeypatch):
    written = []

    async def insert(pool, rows):
        if rows[0].request_id == "first":
            raise asyncpg.DataError("bad value")
        written.extend(row.request_id for row in rows)

    async def write_raises_once(batch):
        if batch[0].request_id == "first":
            raise ValueError("unexpected")
        await real_write(batch)

    monkeypatch.setattr(usage_repo, "insert_rows", insert)
    writer = UsageWriter(None, 10)
    real_write = writer._write
    monkeypatch.setattr(writer, "_write", write_raises_once)
    writer.reserve().fill(a_row("first"))
    writer.start()
    await writer.queue.join()
    writer.reserve().fill(a_row("second"))
    await writer.stop()
    assert written == ["second"]


async def test_stop_writes_every_queued_row_before_it_returns(monkeypatch):
    written = []

    async def insert(pool, rows):
        written.extend(row.request_id for row in rows)

    monkeypatch.setattr(usage_repo, "insert_rows", insert)
    writer = UsageWriter(None, 500)
    writer.start()
    for i in range(250):
        writer.reserve().fill(a_row(str(i)))
    await writer.stop()
    assert written == [str(i) for i in range(250)]
    assert writer.task.done()


async def test_shutdown_waits_for_a_request_that_is_still_ending(monkeypatch):
    monkeypatch.undo()  # this one needs the real sleep
    written = []

    async def insert(pool, rows):
        written.extend(row.request_id for row in rows)

    monkeypatch.setattr(usage_repo, "insert_rows", insert)
    writer = UsageWriter(None, 10)
    writer.start()
    slot = writer.reserve()
    asyncio.get_running_loop().call_later(0.1, slot.fill, a_row("late"))
    await writer.calls_ended()
    await writer.stop()
    assert written == ["late"]


async def test_shutdown_does_not_wait_for_ever_for_a_request_that_never_ends(monkeypatch):
    monkeypatch.undo()
    writer = UsageWriter(None, 10)
    writer.reserve()
    await asyncio.wait_for(writer.calls_ended(timeout=0.05), 1)
    assert writer.reserved == 1


def test_admission_is_refused_once_queued_and_promised_rows_fill_the_buffer():
    writer = UsageWriter(None, 3)
    first, second = writer.reserve(), writer.reserve()
    first.fill(a_row("a"))
    third = writer.reserve()
    with pytest.raises(GatewayError) as refused:
        writer.reserve()
    assert refused.value.code == "usage_backlog_full"
    third.release()
    writer.reserve().fill(a_row("b"))
    second.fill(a_row("c"))
    assert writer.queue.qsize() == 3 and writer.reserved == 0


def test_a_slot_is_given_back_once_however_often_it_is_used():
    writer = UsageWriter(None, 2)
    slot = writer.reserve()
    slot.fill(a_row("a"))
    slot.fill(a_row("again"))
    slot.release()
    other = writer.reserve()
    other.release()
    other.release()
    assert writer.reserved == 0 and writer.queue.qsize() == 1
