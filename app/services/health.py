import asyncio
import logging
import time
from datetime import UTC, datetime

import httpx

from app.clients import provider
from app.config import Target

log = logging.getLogger(__name__)
FAILURES_TO_DOWN = 2


class Health:
    def __init__(self) -> None:
        self.state = "unknown"
        self.since = datetime.now(UTC)
        self.last_latency_ms: int | None = None
        self.consecutive_failures = 0
        self.last_seen: datetime | None = None
        self.credentials_rejected = False

    def seen(self) -> None:
        self.last_seen = datetime.now(UTC)

    def served(self) -> None:
        """A real answer from a provider that has no health URL: the only sign it is up."""
        self.seen()
        if self.state == "unknown" and not self.credentials_rejected:
            self._set("up")

    def record(self, ok: bool, latency_ms: int | None) -> str | None:
        """Returns "down" or "up" when a provider goes down or comes back, else None."""
        self.last_latency_ms = latency_ms
        if ok:
            self.seen()
            if self.credentials_rejected:
                return None
            self.consecutive_failures = 0
            came_back = self.state == "down"
            self._set("up")
            return "up" if came_back else None
        self.consecutive_failures += 1
        if self.consecutive_failures >= FAILURES_TO_DOWN and self.state != "down":
            self._set("down")
            return "down"
        return None

    def mark_down(self) -> str | None:
        self.credentials_rejected = True
        self.consecutive_failures = FAILURES_TO_DOWN
        if self.state == "down":
            return None
        self._set("down")
        return "down"

    def reset(self) -> None:
        self.credentials_rejected = False
        self.consecutive_failures = 0
        self._set("unknown")

    def _set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.since = datetime.now(UTC)


async def check_provider(client: httpx.AsyncClient, status, target: Target) -> None:
    began = time.monotonic()
    try:
        ok = await provider.ping(client, target)
    except httpx.PoolTimeout:
        return  # our own pool is full, which says nothing about the provider
    except httpx.HTTPError:
        ok = False
    latency = int((time.monotonic() - began) * 1000) if ok else None
    status.record_check(target.provider, ok, latency)


async def run_checks(client: httpx.AsyncClient, status, interval_s: float) -> None:
    targets = status.pingable()
    while True:
        try:
            await asyncio.gather(*(check_provider(client, status, t) for t in targets))
        except Exception:
            log.exception("health check round failed")
        await asyncio.sleep(interval_s)
