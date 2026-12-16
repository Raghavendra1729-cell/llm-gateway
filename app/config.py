import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://gateway:gateway@localhost:5433/gateway"
    redis_url: str = "redis://127.0.0.1:6380/0"
    admin_key: str = ""
    trust_x_forwarded_for: bool = False
    api_docs: bool = False
    providers_file: str = "providers.yaml"
    max_body_bytes: int = 1_000_000
    default_max_tokens: int = 1024
    max_tokens_cap: int = 8192
    max_tries: int = 3
    stream_max_seconds: int = 300
    key_cache_ttl_s: int = 60
    key_cache_secret: str = ""
    health_interval_s: float = 5
    breaker_failures: int = 5
    breaker_window_s: float = 30
    breaker_cooldown_s: float = 20
    redis_retry_s: float = 5
    # Per process: the gateway is meant to run as one uvicorn process.
    fallback_rpm: int = 10
    usage_buffer_max: int = 1000
    refusals_flush_s: float = 5
    metrics_token: str = ""
    # A key of its own with a small daily budget; empty switches POST /public/demo off.
    demo_key: str = ""
    demo_base_url: str = "http://127.0.0.1:8100"
    log_level: str = "INFO"
    git_sha: str = "dev"


class ProviderConfig(BaseModel):
    base_url: str
    health_url: str | None = None
    api_key_env: str | None = None
    headers: dict[str, str] = {}
    first_token_timeout_s: float = 10
    timeout_s: float = 60
    supports: list[Literal["response_format", "tools"]] = ["response_format", "tools"]

    @field_validator("headers", mode="before")
    @classmethod
    def drop_empty_headers(cls, value: dict | None) -> dict:
        return {k: v for k, v in (value or {}).items() if v}


class AliasTarget(BaseModel):
    provider: str
    model: str


@dataclass(frozen=True)
class Target:
    provider: str
    config: ProviderConfig
    model: str


class ProvidersConfig(BaseModel):
    providers: dict[str, ProviderConfig]
    aliases: dict[str, list[AliasTarget]]

    @model_validator(mode="after")
    def check_aliases(self) -> "ProvidersConfig":
        for name, targets in self.aliases.items():
            if not targets:
                raise ValueError(f"alias {name} has no targets")
            for target in targets:
                if target.provider not in self.providers:
                    raise ValueError(f"alias {name} uses unknown provider {target.provider}")
        return self


_VAR = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}")


def expand_env(text: str) -> str:
    return _VAR.sub(lambda m: os.environ.get(m[1]) or (m[2] or ""), text)


def expand_strings(value):
    if isinstance(value, str):
        return expand_env(value)
    if isinstance(value, list):
        return [expand_strings(v) for v in value]
    if isinstance(value, dict):
        return {k: expand_strings(v) for k, v in value.items()}
    return value


def load_providers(path: str | Path) -> ProvidersConfig:
    raw = yaml.safe_load(Path(path).read_text())
    return ProvidersConfig.model_validate(expand_strings(raw))
