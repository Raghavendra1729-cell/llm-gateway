import os
from typing import TYPE_CHECKING

from app.config import ProviderConfig, ProvidersConfig, Target
from app.errors import GatewayError

if TYPE_CHECKING:
    from app.services.status import ProviderStatus


def is_unconfigured(provider: ProviderConfig) -> bool:
    return bool(provider.api_key_env) and not os.environ.get(provider.api_key_env or "")


def no_provider_available() -> GatewayError:
    return GatewayError(
        503,
        "no_provider_available",
        "no provider is available for this model",
        {"Retry-After": "5"},
    )


def capabilities_used(body: dict) -> set[str]:
    used = set()
    if body.get("tools") or body.get("functions"):
        used.add("tools")
    response_format = body.get("response_format")
    if response_format and response_format != {"type": "text"}:
        used.add("response_format")
    return used


def targets_for(
    config: ProvidersConfig, alias: str, status: "ProviderStatus", used: set[str] = frozenset()
) -> list[Target]:
    if alias not in config.aliases:
        raise GatewayError(400, "invalid_request", f"unknown model alias: {alias}")
    capable = [
        entry
        for entry in config.aliases[alias]
        if used <= set(config.providers[entry.provider].supports)
    ]
    if not capable:
        raise GatewayError(
            400,
            "invalid_request",
            f"no provider for model {alias} supports {' and '.join(sorted(used))}",
        )
    targets = [
        Target(entry.provider, config.providers[entry.provider], entry.model)
        for entry in capable
        if status.usable(entry.provider)
    ]
    if not targets:
        raise no_provider_available()
    return targets
