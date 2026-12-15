import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime

import asyncpg

from app.repositories import refusals as refusals_repo

log = logging.getLogger(__name__)

BY_CODE = {
    "rate_limit_exceeded": "rate_limited",
    "user_rate_limit_exceeded": "user_rate_limited",
    "budget_exceeded": "budget_exceeded",
    "limiter_unavailable": "limiter_unavailable",
    "usage_backlog_full": "usage_backlog_full",
}


class Refusals:
    """Requests refused at admission, counted per minute, key and status. Counters, not rows,
    so a key cannot fill the table by being refused over and over."""

    def __init__(self, pool: asyncpg.Pool, now: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.pool = pool
        self.now = now
        self.counts: dict[tuple[datetime, str, str], int] = {}

    def count(self, key_id: str, code: str) -> None:
        status = BY_CODE.get(code)
        if status:
            minute = self.now().replace(second=0, microsecond=0)
            self.counts[minute, key_id, status] = self.counts.get((minute, key_id, status), 0) + 1

    async def flush(self) -> None:
        counts, self.counts = self.counts, {}
        if not counts:
            return
        try:
            await refusals_repo.add(self.pool, counts)
        except BaseException as exc:
            for slot, number in counts.items():
                self.counts[slot] = self.counts.get(slot, 0) + number
            if not isinstance(exc, Exception):
                raise
            log.warning("could not write refused counts", extra={"reason": type(exc).__name__})

    async def run(self, interval_s: float) -> None:
        while True:
            await asyncio.sleep(interval_s)
            await self.flush()
