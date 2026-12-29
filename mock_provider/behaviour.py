import os
from collections import deque
from dataclasses import asdict, dataclass, field
from itertools import cycle, islice

from pydantic import BaseModel, ConfigDict, Field

ENV_FIELDS = {
    "MOCK_LATENCY_MS": ("latency_ms", int),
    "MOCK_TOKENS_PER_SECOND": ("tokens_per_second", float),
    "MOCK_ERROR_RATE": ("error_rate", float),
    "MOCK_ERROR_STATUS": ("error_status", int),
    "MOCK_MAX_WORDS": ("max_words", int),
}


class Behaviour(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    latency_ms: int = Field(0, ge=0)
    # When set, each answer waits a random time between latency_ms and this.
    latency_max_ms: int | None = Field(None, ge=0)
    tokens_per_second: float = Field(0, ge=0)
    error_rate: float = Field(0, ge=0, le=1)
    error_status: int = Field(500, ge=400, le=599)
    hang: bool = False
    down: bool = False
    fail_after_tokens: int | None = Field(None, ge=0)
    include_usage: bool = True
    max_words: int = Field(64, ge=0)
    # Words to answer with, repeated as often as needed. Empty: tok0 tok1 tok2.
    text: str = ""
    # A model with an error rate of its own: 1 always fails, 0 never does.
    model_error_rates: dict[str, float] = {}

    @classmethod
    def from_env(cls) -> "Behaviour":
        values = {
            field: convert(os.environ[name])
            for name, (field, convert) in ENV_FIELDS.items()
            if os.environ.get(name)
        }
        return cls(**values)

    def update(self, changes: dict) -> None:
        merged = Behaviour.model_validate(self.model_dump() | changes)
        for name in Behaviour.model_fields:
            setattr(self, name, getattr(merged, name))


@dataclass
class Stats:
    requests: int = 0
    completed: int = 0
    cancelled: int = 0
    prompt_tokens_sent: int = 0
    completion_tokens_sent: int = 0
    active: int = 0
    request_ids: deque = field(default_factory=lambda: deque(maxlen=50))
    shared_secret_seen: deque = field(default_factory=lambda: deque(maxlen=50))
    last_body_keys: list = field(default_factory=list)

    def reset(self) -> None:
        in_flight = self.active
        self.__init__()
        self.active = in_flight

    def as_dict(self) -> dict:
        out = asdict(self)
        out["request_ids"] = list(self.request_ids)
        out["shared_secret_seen"] = list(self.shared_secret_seen)
        return out


def count_prompt_tokens(messages: list[dict]) -> int:
    total = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += len(content.split())
        elif isinstance(content, list):
            for part in content:
                text = part.get("text") if isinstance(part, dict) else None
                if isinstance(text, str):
                    total += len(text.split())
    return total


def answer_words(count: int, text: str = "") -> list[str]:
    if text:
        return list(islice(cycle(text.split()), count))
    return [f"tok{i}" for i in range(count)]
