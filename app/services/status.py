import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.config import ProviderConfig, ProvidersConfig, Target
from app.services.breaker import Breaker
from app.services.health import Health
from app.services.metrics import Metrics

log = logging.getLogger(__name__)
RECENT = timedelta(minutes=10)


def is_unconfigured(provider: ProviderConfig) -> bool:
    return bool(provider.api_key_env) and not os.environ.get(provider.api_key_env or "")


class ProviderStatus:
    """Health, breaker and manual switch for every provider, in this process only."""

    def __init__(
        self,
        config: ProvidersConfig,
        *,
        failures: int,
        window_s: float,
        cooldown_s: float,
        clock: Callable[[], float] = time.monotonic,
        on_event: Callable[[str, str], object] | None = None,
        metrics: Metrics,
    ):
        self.config = config
        self.on_event = on_event
        self.metrics = metrics
        self.health = {name: Health() for name in config.providers}
        self.disabled: set[str] = set()
        self.breakers = {
            name: Breaker(name, failures, window_s, cooldown_s, clock, self._emit)
            for name in config.providers
        }
        for name in config.providers:
            self._gauges(name)

    def state(self, name: str) -> str:
        if is_unconfigured(self.config.providers[name]):
            return "unconfigured"
        if name in self.disabled:
            return "disabled"
        return self.health[name].state

    def usable(self, name: str) -> bool:
        return self.state(name) in ("up", "unknown") and self.breakers[name].allows()

    def public_state(self, name: str) -> str:
        """`up` needs a good answer or ping in the last ten minutes. Without one the provider is
        only `idle`: it may be tried, but nothing recent shows that it works."""
        if not self.usable(name):
            return "down"
        seen = self.health[name].last_seen
        return "up" if seen and datetime.now(UTC) - seen <= RECENT else "idle"

    def begin(self, name: str) -> int | None:
        if self.state(name) not in ("up", "unknown"):
            return None
        return self.breakers[name].begin()

    def release(self, name: str, generation: int) -> None:
        self.breakers[name].release(generation)

    def succeeded(self, name: str, generation: int) -> None:
        if self.config.providers[name].health_url is None:
            self.health[name].served()
        else:
            self.health[name].seen()
        self.breakers[name].success(generation)

    def failed(self, name: str, generation: int) -> None:
        self.breakers[name].failure(generation)

    def rejected_credentials(self, name: str, generation: int) -> None:
        self.release(name, generation)
        self._health_event(name, self.health[name].mark_down())

    def failover(self, source: str, target: str) -> None:
        log.warning("failover", extra={"from_provider": source, "to_provider": target})
        self.metrics.failovers.labels(source, target).inc()

    def record_check(self, name: str, ok: bool, latency_ms: int | None) -> None:
        self._health_event(name, self.health[name].record(ok, latency_ms))

    def pingable(self) -> list[Target]:
        return [
            Target(name, config, "")
            for name, config in self.config.providers.items()
            if config.health_url and not is_unconfigured(config)
        ]

    def set_enabled(self, name: str, enabled: bool) -> None:
        if enabled:
            self.health[name].reset()
        if enabled == (name not in self.disabled):
            self._gauges(name)
            return
        self.disabled.symmetric_difference_update({name})
        self.health[name].since = datetime.now(UTC)
        self._emit(name, "enabled" if enabled else "disabled")

    def snapshot(self, name: str) -> dict:
        health = self.health[name]
        return {
            "name": name,
            "state": self.state(name),
            "breaker": self.breakers[name].state,
            "consecutive_failures": health.consecutive_failures,
            "since": health.since,
            "last_latency_ms": health.last_latency_ms,
            "last_seen": health.last_seen,
            "enabled": name not in self.disabled,
            "health_check": self.config.providers[name].health_url is not None,
        }

    def _health_event(self, name: str, event: str | None) -> None:
        if event:
            self._emit(name, event)
        else:
            self._gauges(name)

    def _emit(self, name: str, event: str) -> None:
        log.info("provider event", extra={"provider": name, "event": event})
        self._gauges(name)
        if self.on_event:
            self.on_event(name, event)

    def _gauges(self, name: str) -> None:
        up = self.state(name) in ("up", "unknown")
        self.metrics.provider_up.labels(name).set(int(up))
        self.metrics.breaker_open.labels(name).set(int(self.breakers[name].state == "open"))
