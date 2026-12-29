"""A fake provider inside the gateway, so the demo costs no real tokens.

It is the same mock the tests use, mounted at /sim and given a human-looking latency and a few
failures. Only callers on this machine get an answer, so the public cannot reach it through Caddy.
"""

from starlette.types import ASGIApp, Receive, Scope, Send

from app.errors import error_response
from mock_provider.app import create_mock_app
from mock_provider.behaviour import Behaviour

LOOPBACK = {"127.0.0.1", "::1"}


class LoopbackOnly:
    """Answers 404 to every caller that is not on this machine. X-Forwarded-For is not read."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        client = scope.get("client")
        if scope["type"] == "http" and (client is None or client[0] not in LOOPBACK):
            response = error_response(404, "not_found", "not found")
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def sim_app() -> ASGIApp:
    behaviour = Behaviour(
        latency_ms=150,
        latency_max_ms=900,
        error_rate=0.08,
        error_status=503,
        text="Hello from the simulated provider. A real model would answer here.",
        model_error_rates={"sim-broken": 1, "sim-steady": 0},
    )
    return LoopbackOnly(create_mock_app(behaviour))
