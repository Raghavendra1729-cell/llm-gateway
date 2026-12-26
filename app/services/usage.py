import asyncio
import logging
import time
from dataclasses import dataclass, field

import asyncpg

from app.clients.db import DB_ERRORS
from app.errors import GatewayError
from app.repositories import usage as usage_repo
from app.repositories.usage import UsageRow
from app.services.metrics import Metrics

log = logging.getLogger(__name__)

BATCH = 100
DATA_ERRORS = (asyncpg.DataError, asyncpg.IntegrityConstraintViolationError)


@dataclass
class CallRecord:
    prompt_estimate: int = 0
    started: float = field(default_factory=time.monotonic)
    provider: str | None = None
    model: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    tokens_estimated: bool = False
    status: str | None = None
    failovers: int = 0
    ttft_ms: int | None = None
    total_ms: int = 0
    upstream_s: float = 0.0
    generation: int | None = None

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)

    @property
    def gateway_ms(self) -> int:
        return max(0, self.total_ms - int(self.upstream_s * 1000))


def to_row(
    gateway_id: str, client_request_id: str, key_id: str, alias: str, result: CallRecord
) -> UsageRow:
    return UsageRow(
        request_id=gateway_id,
        client_request_id=client_request_id,
        key_id=key_id,
        alias=alias,
        provider=result.provider,
        model=result.model,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        tokens_estimated=result.tokens_estimated,
        status=result.status,
        failovers=result.failovers,
        ttft_ms=result.ttft_ms,
        total_ms=result.total_ms,
        gateway_ms=result.gateway_ms,
    )


class Slot:
    """A place in the usage queue held for one admitted request. Used once: fill or release."""

    def __init__(self, writer: "UsageWriter"):
        self.writer = writer
        self.held = True

    def fill(self, row: UsageRow) -> None:
        if self.held:
            self.release()
            self.writer.queue.put_nowait(row)

    def release(self) -> None:
        if self.held:
            self.held = False
            self.writer.reserved -= 1


class UsageWriter:
    def __init__(self, pool: asyncpg.Pool, max_size: int, metrics: Metrics | None = None):
        self.pool = pool
        self.max_size = max_size
        self.metrics = metrics
        self.queue: asyncio.Queue[UsageRow] = asyncio.Queue()
        self.reserved = 0
        self.task: asyncio.Task | None = None
        self.writing = 0

    def start(self) -> None:
        self.task = asyncio.create_task(self._run())

    def unwritten(self) -> int:
        return self.queue.qsize() + self.writing

    def reserve(self) -> Slot:
        if self.unwritten() + self.reserved >= self.max_size:
            raise GatewayError(503, "usage_backlog_full", "usage writes are backed up")
        self.reserved += 1
        return Slot(self)

    async def calls_ended(self, timeout: float = 2) -> None:
        """At shutdown: uvicorn cancels open requests but does not wait for them, and each one
        still has to put its row in the queue."""
        deadline = time.monotonic() + timeout
        while self.reserved and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        if self.reserved:
            log.error("requests still open at shutdown", extra={"requests": self.reserved})

    async def stop(self, timeout: float = 5) -> None:
        try:
            await asyncio.wait_for(self.queue.join(), timeout)
        except TimeoutError:
            log.error(
                "usage rows left unwritten",
                extra={"rows": self.unwritten()},
            )
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def _run(self) -> None:
        while True:
            batch = [await self.queue.get()]
            while len(batch) < BATCH and not self.queue.empty():
                batch.append(self.queue.get_nowait())
            self.writing = len(batch)
            try:
                await self._write(batch)
            except Exception:
                log.exception("usage batch dropped", extra={"rows": len(batch)})
            self.writing = 0
            for _ in batch:
                self.queue.task_done()

    async def _write(self, batch: list[UsageRow]) -> None:
        # _insert only gives up on an error that waiting cannot fix. One row is the cause, so the
        # rows go in one by one and only that one is dropped.
        try:
            await self._insert(batch)
        except Exception:
            for row in batch:
                try:
                    await self._insert([row])
                except Exception as exc:
                    self._drop(row, exc)

    def _drop(self, row: UsageRow, exc: Exception) -> None:
        log.error(
            "bad usage row dropped",
            extra={"gateway_request_id": row.request_id, "reason": type(exc).__name__},
        )
        if self.metrics:
            self.metrics.usage_rows_dropped.inc()

    async def _insert(self, rows: list[UsageRow]) -> None:
        """Retries for as long as the database is the problem; the queue limit bounds the wait.

        A row Postgres rejects, or an error that is not a database error at all, is raised at
        once: retrying it would block every row behind it for ever.
        """
        delay = 0.5
        while True:
            try:
                await usage_repo.insert_rows(self.pool, rows)
                return
            except DATA_ERRORS:
                raise
            except DB_ERRORS as exc:
                log.warning("usage write failed, retrying", extra={"reason": type(exc).__name__})
                await asyncio.sleep(delay)
                delay = min(delay * 2, 5)
