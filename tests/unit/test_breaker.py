from app.services.breaker import Breaker


class Setup:
    def __init__(self, failures=3, window_s=10, cooldown_s=5):
        self.now = 0.0
        self.events: list[str] = []
        self.breaker = Breaker(
            "p",
            failures,
            window_s,
            cooldown_s,
            clock=lambda: self.now,
            on_change=lambda name, event: self.events.append(event),
        )

    def fail(self, times: int) -> None:
        for _ in range(times):
            self.breaker.failure(self.breaker.generation)


def test_opens_at_the_failure_count():
    s = Setup()
    s.fail(2)
    assert s.breaker.state == "closed" and s.breaker.allows()
    s.fail(1)
    assert s.breaker.state == "open" and not s.breaker.allows()
    assert s.events == ["breaker_open"]


def test_failures_outside_the_window_do_not_count():
    s = Setup()
    s.fail(2)
    s.now = 11
    s.fail(1)
    assert s.breaker.state == "closed"
    s.fail(2)
    assert s.breaker.state == "open"


def test_one_trial_after_the_cooldown_and_others_wait():
    s = Setup()
    s.fail(3)
    s.now = 4.9
    assert s.breaker.begin() is None
    s.now = 5
    assert s.breaker.begin() is not None
    assert s.breaker.state == "half_open"
    assert not s.breaker.allows() and s.breaker.begin() is None
    assert s.events == ["breaker_open", "breaker_half_open"]


def test_successful_trial_closes_and_clears_the_count():
    s = Setup()
    s.fail(3)
    s.now = 5
    gen = s.breaker.begin()
    s.breaker.success(gen)
    assert s.breaker.state == "closed" and s.breaker.allows()
    s.fail(2)
    assert s.breaker.state == "closed"
    assert s.events[-1] == "breaker_closed"


def test_failed_trial_reopens_for_a_full_cooldown():
    s = Setup()
    s.fail(3)
    s.now = 5
    gen = s.breaker.begin()
    s.breaker.failure(gen)
    assert s.breaker.state == "open"
    s.now = 9.9
    assert not s.breaker.allows()
    s.now = 10
    assert s.breaker.allows()


def test_released_trial_lets_the_next_request_try():
    s = Setup()
    s.fail(3)
    s.now = 5
    gen = s.breaker.begin()
    assert gen is not None
    s.breaker.release(gen)
    assert s.breaker.allows() and s.breaker.begin() is not None


def test_late_failures_while_open_are_ignored():
    s = Setup()
    s.fail(3)
    s.fail(10)
    s.now = 5
    assert s.breaker.allows()
    assert s.events == ["breaker_open"]


class HalfOpen(Setup):
    """A request that began while closed, then the breaker opened and a trial started."""

    def __init__(self):
        super().__init__()
        self.old = self.breaker.begin()
        self.fail(3)
        self.now = 5
        self.trial = self.breaker.begin()
        assert self.breaker.state == "half_open"


def test_late_success_from_before_the_open_does_not_close_a_half_open_breaker():
    s = HalfOpen()
    s.breaker.success(s.old)
    assert s.breaker.state == "half_open" and s.breaker.trial_running


def test_late_failure_from_before_the_open_does_not_reopen_a_half_open_breaker():
    s = HalfOpen()
    s.breaker.failure(s.old)
    assert s.breaker.state == "half_open" and s.breaker.trial_running


def test_late_release_from_before_the_open_keeps_the_trial_slot():
    s = HalfOpen()
    s.breaker.release(s.old)
    assert s.breaker.begin() is None


def test_only_the_trial_decides_a_half_open_breaker():
    s = HalfOpen()
    s.breaker.success(s.trial)
    assert s.breaker.state == "closed"
