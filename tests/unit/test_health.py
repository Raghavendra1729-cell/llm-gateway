from app.config import AliasTarget, ProviderConfig, ProvidersConfig
from app.services.metrics import Metrics
from app.services.status import ProviderStatus


def setup() -> tuple[ProviderStatus, list[tuple[str, str]]]:
    events: list[tuple[str, str]] = []
    config = ProvidersConfig(
        providers={"p": ProviderConfig(base_url="http://p")},
        aliases={"x": [AliasTarget(provider="p", model="m")]},
    )
    status = ProviderStatus(
        config,
        failures=2,
        window_s=30,
        cooldown_s=5,
        on_event=lambda name, event: events.append((name, event)),
        metrics=Metrics(),
    )
    return status, events


def test_good_ping_does_not_clear_rejected_credentials():
    status, events = setup()
    generation = status.begin("p")
    assert generation is not None
    status.rejected_credentials("p", generation)
    assert status.state("p") == "down"
    assert not status.usable("p")
    assert events == [("p", "down")]

    status.record_check("p", True, 12)
    assert status.state("p") == "down"
    assert not status.usable("p")
    assert events == [("p", "down")]


def test_re_enabling_clears_rejected_credentials():
    status, _ = setup()
    generation = status.begin("p")
    assert generation is not None
    status.rejected_credentials("p", generation)
    status.record_check("p", True, 12)

    status.set_enabled("p", True)
    assert status.state("p") == "unknown"
    assert status.usable("p")

    status.record_check("p", True, 8)
    assert status.state("p") == "up"
    assert status.usable("p")


def test_failed_pings_still_recover_on_a_good_ping():
    status, events = setup()
    status.record_check("p", False, None)
    assert status.state("p") == "unknown"
    status.record_check("p", False, None)
    assert status.state("p") == "down"
    assert not status.usable("p")

    status.record_check("p", True, 15)
    assert status.state("p") == "up"
    assert status.usable("p")
    assert events == [("p", "down"), ("p", "up")]


def test_rejected_credentials_while_already_down_blocks_ping_recovery():
    status, events = setup()
    generation = status.begin("p")
    assert generation is not None
    status.record_check("p", False, None)
    status.record_check("p", False, None)
    status.rejected_credentials("p", generation)

    status.record_check("p", True, 10)
    assert status.state("p") == "down"
    assert not status.usable("p")
    assert events == [("p", "down")]
