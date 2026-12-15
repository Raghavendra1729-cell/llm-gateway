import logging
import math
import socket
import time
from collections.abc import Callable

from redis.asyncio import BlockingConnectionPool, Redis
from redis.exceptions import ConnectionError as RedisConnectionError

log = logging.getLogger(__name__)

DOWN = "down"
UNSURE = "unsure"


def classify(exc: BaseException) -> str:
    """DOWN when no command can have reached Redis, else UNSURE (it may have run the command).

    A refused connection or a failed name lookup can only happen while opening the socket, and
    redis-py keeps the original OSError as the cause of its ConnectionError.
    """
    if not isinstance(exc, RedisConnectionError):
        return UNSURE
    cause = exc.__cause__
    while cause is not None:
        if isinstance(cause, (ConnectionRefusedError, socket.gaierror)):
            return DOWN
        cause = cause.__cause__
    return UNSURE


class RedisGuard:
    """After a Redis failure, callers skip Redis for `retry_s` seconds instead of waiting on it."""

    def __init__(self, retry_s: float, metrics=None, clock: Callable[[], float] = time.monotonic):
        self.retry_s = retry_s
        self.metrics = metrics
        self.clock = clock
        self.reason: str | None = None
        self.until = 0.0
        self.unsure_until = 0.0

    def is_open(self) -> bool:
        return self.reason is not None and self.clock() < self.until

    def skip(self) -> bool:
        """True when the caller must not use Redis. The first call after the wait is the probe."""
        if self.reason is None:
            return False
        now = self.clock()
        if now < self.until:
            return True
        self.until = now + self.retry_s  # others keep skipping until the probe answers
        return False

    def retry_in(self) -> int:
        return max(1, math.ceil(self.until - self.clock()))

    def failure(self, exc: Exception) -> str:
        if self.metrics:
            self.metrics.redis_errors.inc()
        reason = classify(exc)
        now = self.clock()
        if reason == UNSURE:
            self.unsure_until = now + self.retry_s
        elif now < self.unsure_until:
            # A command from just before may still run in Redis, so do not fall back yet.
            reason = UNSURE
        if reason != self.reason:
            log.warning(
                "redis unavailable, skipping it for %ss",
                self.retry_s,
                extra={"reason": reason, "error": type(exc).__name__},
            )
        self.reason = reason
        self.until = now + self.retry_s
        return reason

    def success(self) -> None:
        if self.reason is not None:
            log.info("redis is back")
            self.reason = None


def create_redis(url: str) -> Redis:
    pool = BlockingConnectionPool.from_url(
        url,
        max_connections=100,
        timeout=5,
        decode_responses=True,
        socket_timeout=2,
        socket_connect_timeout=2,
    )
    return Redis(connection_pool=pool)
