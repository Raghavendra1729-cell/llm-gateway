import time
from collections import deque
from collections.abc import Callable

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


class Breaker:
    def __init__(
        self,
        name: str,
        failures: int,
        window_s: float,
        cooldown_s: float,
        clock: Callable[[], float] = time.monotonic,
        on_change: Callable[[str, str], object] | None = None,
    ):
        self.name = name
        self.failures = failures
        self.window_s = window_s
        self.cooldown_s = cooldown_s
        self.clock = clock
        self.on_change = on_change
        self.state = CLOSED
        self.recent: deque[float] = deque()
        self.opened_at = 0.0
        self.trial_running = False
        self.generation = 0

    def allows(self) -> bool:
        if self.state == OPEN:
            return self.clock() - self.opened_at >= self.cooldown_s
        if self.state == HALF_OPEN:
            return not self.trial_running
        return True

    def begin(self) -> int | None:
        """Call right before a request goes out. Returns the generation it was admitted under.

        Claims the single trial slot when half open. Outcomes from an older generation are
        ignored, so a request that began before the breaker opened cannot decide the trial.
        """
        if not self.allows():
            return None
        if self.state == OPEN:
            self._set(HALF_OPEN)
        if self.state == HALF_OPEN:
            self.trial_running = True
        return self.generation

    def release(self, generation: int) -> None:
        if generation == self.generation:
            self.trial_running = False

    def success(self, generation: int) -> None:
        if generation == self.generation and self.state == HALF_OPEN:
            self._set(CLOSED)

    def failure(self, generation: int) -> None:
        if generation != self.generation:
            return
        now = self.clock()
        if self.state == HALF_OPEN:
            self._set(OPEN)
        elif self.state == CLOSED:
            self.recent.append(now)
            while now - self.recent[0] > self.window_s:
                self.recent.popleft()
            if len(self.recent) >= self.failures:
                self._set(OPEN)

    def _set(self, state: str) -> None:
        self.state = state
        self.generation += 1
        self.recent.clear()
        self.trial_running = False
        if state == OPEN:
            self.opened_at = self.clock()
        if self.on_change:
            self.on_change(self.name, f"breaker_{state}")
