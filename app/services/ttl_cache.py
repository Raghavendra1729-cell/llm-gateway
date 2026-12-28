import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any


class TTLCache:
    """Keeps each answer for a short time so many readers share one database query.

    Two readers asking for the same missing key at once run the loader once: the second waits
    on the key's lock and then finds the stored answer. Failed loads are not stored.
    """

    def __init__(
        self,
        ttl_s: float = 5.0,
        max_entries: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.ttl_s = ttl_s
        self.max_entries = max_entries
        self.clock = clock
        self.entries: dict[str, tuple[float, Any]] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    def fresh(self, key: str) -> tuple[bool, Any]:
        entry = self.entries.get(key)
        if entry is not None and self.clock() < entry[0]:
            return True, entry[1]
        return False, None

    def store(self, key: str, value: Any, ttl_s: float | None = None) -> None:
        now = self.clock()
        self.entries[key] = (now + (self.ttl_s if ttl_s is None else ttl_s), value)
        if len(self.entries) > self.max_entries:
            for old in [k for k, (expires, _) in self.entries.items() if expires <= now]:
                del self.entries[old]
        while len(self.entries) > self.max_entries:
            del self.entries[next(iter(self.entries))]

    def clear(self) -> None:
        self.entries.clear()

    async def get(
        self, key: str, load: Callable[[], Awaitable[Any]], ttl_s: float | None = None
    ) -> Any:
        """Returns the stored answer for `key`; `ttl_s` overrides the default for this answer."""
        hit, value = self.fresh(key)
        if hit:
            return value
        lock = self.locks.setdefault(key, asyncio.Lock())
        async with lock:
            hit, value = self.fresh(key)
            if hit:
                return value
            try:
                value = await load()
            finally:
                self.locks.pop(key, None)
            self.store(key, value, ttl_s)
            return value
