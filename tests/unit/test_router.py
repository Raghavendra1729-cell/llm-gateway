from datetime import timedelta

import pytest

from app.config import AliasTarget, ProviderConfig, ProvidersConfig
from app.errors import GatewayError
from app.services.metrics import Metrics
from app.services.router import capabilities_used, targets_for
from app.services.status import ProviderStatus


def config() -> ProvidersConfig:
    return ProvidersConfig(
        providers={
            "paid": ProviderConfig(base_url="http://a", api_key_env="ROUTER_TEST_KEY"),
            "mock": ProviderConfig(base_url="http://b"),
            "backup": ProviderConfig(base_url="http://c"),
        },
        aliases={
            "main": [
                AliasTarget(provider="paid", model="m1"),
                AliasTarget(provider="mock", model="m2"),
                AliasTarget(provider="backup", model="m3"),
            ]
        },
    )


def status(clock=lambda: 0.0) -> ProviderStatus:
    return ProviderStatus(
        config(), failures=2, window_s=30, cooldown_s=20, clock=clock, metrics=Metrics()
    )


def names(providers: ProviderStatus) -> list[str]:
    return [t.provider for t in targets_for(config(), "main", providers)]


def test_unconfigured_provider_is_skipped(monkeypatch):
    monkeypatch.delenv("ROUTER_TEST_KEY", raising=False)
    assert names(status()) == ["mock", "backup"]


def test_configured_provider_keeps_order(monkeypatch):
    monkeypatch.setenv("ROUTER_TEST_KEY", "secret")
    assert names(status()) == ["paid", "mock", "backup"]


def test_down_provider_is_skipped(monkeypatch):
    monkeypatch.setenv("ROUTER_TEST_KEY", "secret")
    providers = status()
    providers.record_check("mock", False, None)
    assert "mock" in names(providers)
    providers.record_check("mock", False, None)
    assert names(providers) == ["paid", "backup"]
    providers.record_check("mock", True, 3)
    assert names(providers) == ["paid", "mock", "backup"]


def test_disabled_provider_is_skipped_until_enabled(monkeypatch):
    monkeypatch.setenv("ROUTER_TEST_KEY", "secret")
    providers = status()
    providers.set_enabled("paid", False)
    assert names(providers) == ["mock", "backup"]
    providers.set_enabled("paid", True)
    assert names(providers) == ["paid", "mock", "backup"]


def test_provider_with_open_breaker_is_skipped(monkeypatch):
    monkeypatch.setenv("ROUTER_TEST_KEY", "secret")
    providers = status()
    providers.failed("backup", providers.breakers["backup"].generation)
    providers.failed("backup", providers.breakers["backup"].generation)
    assert names(providers) == ["paid", "mock"]


def test_open_breaker_is_tried_again_after_the_cooldown(monkeypatch):
    monkeypatch.setenv("ROUTER_TEST_KEY", "secret")
    now = [0.0]
    providers = status(lambda: now[0])
    providers.failed("backup", providers.breakers["backup"].generation)
    providers.failed("backup", providers.breakers["backup"].generation)
    now[0] = 21
    assert names(providers) == ["paid", "mock", "backup"]


def test_alias_with_nothing_usable_is_503(monkeypatch):
    monkeypatch.delenv("ROUTER_TEST_KEY", raising=False)
    providers = status()
    providers.set_enabled("mock", False)
    providers.set_enabled("backup", False)
    with pytest.raises(GatewayError) as err:
        targets_for(config(), "main", providers)
    assert err.value.status == 503 and err.value.code == "no_provider_available"


def test_unknown_alias_is_400():
    with pytest.raises(GatewayError) as err:
        targets_for(config(), "nope", status())
    assert err.value.status == 400


def test_status_reports_each_state(monkeypatch):
    monkeypatch.delenv("ROUTER_TEST_KEY", raising=False)
    providers = status()
    providers.set_enabled("backup", False)
    providers.record_check("mock", True, 4)
    assert providers.state("paid") == "unconfigured"
    assert providers.state("backup") == "disabled"
    assert providers.state("mock") == "up"


def capability_config(first_supports: list[str]) -> ProvidersConfig:
    return ProvidersConfig(
        providers={
            "first": ProviderConfig(base_url="http://a", supports=first_supports),
            "second": ProviderConfig(base_url="http://b"),
        },
        aliases={
            "x": [
                AliasTarget(provider="first", model="m"),
                AliasTarget(provider="second", model="m"),
            ],
            "only-first": [AliasTarget(provider="first", model="m")],
        },
    )


def capable(alias: str, used: set[str], first_supports: list[str]) -> list[str]:
    config = capability_config(first_supports)
    providers = ProviderStatus(
        config, failures=2, window_s=30, cooldown_s=20, clock=lambda: 0.0, metrics=Metrics()
    )
    return [t.provider for t in targets_for(config, alias, providers, used)]


def test_provider_without_a_capability_is_skipped():
    assert capable("x", {"tools"}, []) == ["second"]
    assert capable("x", {"response_format"}, ["tools"]) == ["second"]
    assert capable("x", {"tools"}, ["tools"]) == ["first", "second"]
    assert capable("x", set(), []) == ["first", "second"]


def test_alias_with_no_capable_provider_is_a_400_naming_the_field():
    with pytest.raises(GatewayError) as caught:
        capable("only-first", {"tools"}, [])
    assert caught.value.status == 400
    assert caught.value.code == "invalid_request"
    assert "no provider for model only-first supports tools" in caught.value.message


def test_capabilities_used():
    tools = [{"type": "function", "function": {"name": "f"}}]
    assert capabilities_used({"tools": tools}) == {"tools"}
    assert capabilities_used({"functions": [{"name": "f"}]}) == {"tools"}
    assert capabilities_used({"response_format": {"type": "json_object"}}) == {"response_format"}
    plain = {"tools": [], "tool_choice": "none", "response_format": {"type": "text"}}
    assert capabilities_used(plain) == set()


def test_public_state_says_when_the_last_good_sign_is_old():
    providers = status()
    assert providers.public_state("mock") == "idle"
    providers.health["mock"].seen()
    assert providers.public_state("mock") == "up"
    providers.health["mock"].last_seen -= timedelta(minutes=11)
    assert providers.public_state("mock") == "idle"
    providers.set_enabled("mock", False)
    assert providers.public_state("mock") == "down"
