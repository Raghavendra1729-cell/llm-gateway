"""Python can read these bodies but not send them on as JSON. That is not the provider's fault."""

import json
from types import SimpleNamespace

import httpx
import pytest

from app.config import ProvidersConfig
from app.errors import GatewayError
from app.schemas.chat import ChatRequest
from app.services.chat import Call, handle
from app.services.metrics import Metrics
from app.services.status import ProviderStatus
from app.services.usage import UsageWriter


@pytest.mark.parametrize("stream", ["true", "false"])
@pytest.mark.parametrize(
    "fields",
    [
        '"messages": [{"role": "user", "content": "hi"}], "temperature": 1e999',
        '"messages": [{"role": "user", "content": "\\ud800"}]',
    ],
)
async def test_it_is_a_400_and_never_reaches_a_provider_or_its_breaker(fields, stream):
    config = ProvidersConfig.model_validate(
        {
            "providers": {"a": {"base_url": "http://a"}},
            "aliases": {"x": [{"provider": "a", "model": "m"}]},
        }
    )
    metrics = Metrics()
    status = ProviderStatus(config, failures=5, window_s=30, cooldown_s=20, metrics=metrics)
    sent = []
    transport = httpx.MockTransport(lambda request: sent.append(request) or httpx.Response(200))
    body = ChatRequest(**json.loads(f'{{"model": "x", "stream": {stream}, {fields}}}'))
    async with httpx.AsyncClient(transport=transport) as client:
        state = SimpleNamespace(
            settings=SimpleNamespace(default_max_tokens=10, max_tokens_cap=100, max_tries=3),
            providers=config,
            provider_status=status,
            usage=UsageWriter(None, 10),
            http=client,
        )
        for _ in range(6):
            with pytest.raises(GatewayError) as caught:
                await handle(Call(state, None, "x", "client-1"), body)
            assert (caught.value.status, caught.value.code) == (400, "invalid_request")
    assert sent == []
    assert state.usage.reserved == 0
    assert status.breakers["a"].state == "closed"
