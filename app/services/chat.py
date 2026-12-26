import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

from app.errors import GatewayError
from app.repositories.keys import ApiKey
from app.schemas.chat import ChatRequest
from app.services import proxy, router, tokens, usage
from app.services.limiter import Admission
from app.services.usage import CallRecord

access_log = logging.getLogger("gateway.access")


def observe(metrics, alias: str, result: CallRecord) -> None:
    metrics.requests.labels(alias, result.provider or "none", result.status).inc()
    metrics.added_latency.observe(result.gateway_ms / 1000)
    if result.ttft_ms is not None:
        metrics.ttft.labels(result.provider).observe(result.ttft_ms / 1000)
    metrics.tokens.labels("prompt").inc(result.prompt_tokens)
    metrics.tokens.labels("completion").inc(result.completion_tokens)


@dataclass
class Reply:
    headers: dict[str, str]
    payload: dict | None = None
    stream: AsyncIterator[bytes] | None = None


class Call:
    def __init__(self, state, key: ApiKey, alias: str, client_request_id: str):
        self.state = state
        self.key = key
        self.alias = alias
        self.client_request_id = client_request_id
        self.gateway_id = f"gw_{uuid.uuid4().hex}"
        self.admission: Admission | None = None
        self.admitting: asyncio.Task | None = None
        self.slot: usage.Slot | None = None
        self.result = CallRecord()
        self.settled: asyncio.Task | None = None
        self.opened: proxy.OpenStream | None = None
        self.relay: AsyncIterator[bytes] | None = None

    def headers(self, remaining_tokens: int | None = None) -> dict[str, str]:
        result, admission = self.result, self.admission
        headers = {
            "X-Gateway-Provider": result.provider or "",
            "X-Gateway-Failovers": str(result.failovers),
            "X-Gateway-Request-Id": self.gateway_id,
        }
        if admission.remaining_requests is not None:
            headers["X-RateLimit-Remaining-Requests"] = str(admission.remaining_requests)
        remaining = remaining_tokens if remaining_tokens is not None else admission.remaining_tokens
        if remaining is not None:
            headers["X-RateLimit-Remaining-Tokens"] = str(remaining)
        return headers

    def finish(self) -> asyncio.Task:
        """Settle limits, queue the usage row and log, once. Safe to call while being cancelled."""
        if self.settled is not None:
            return self.settled
        result = self.result
        result.total_ms = result.elapsed_ms()
        self.slot.fill(
            usage.to_row(self.gateway_id, self.client_request_id, self.key.id, self.alias, result)
        )
        observe(self.state.metrics, self.alias, result)
        access_log.info(
            "chat request",
            extra={
                "gateway_request_id": self.gateway_id,
                "key_prefix": self.key.key_prefix,
                "alias": self.alias,
                "provider": result.provider,
                "status": result.status,
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "failovers": result.failovers,
                "ttft_ms": result.ttft_ms,
                "total_ms": result.total_ms,
                "gateway_ms": result.gateway_ms,
            },
        )
        self.settled = asyncio.create_task(
            self.state.limiter.settle(
                self.admission,
                result.prompt_tokens + result.completion_tokens,
                refund_requests=result.provider is None,
            )
        )
        self.state.background.add(self.settled)
        self.settled.add_done_callback(self.state.background.discard)
        return self.settled

    def charge_reservation(self, status: str) -> None:
        """Ended before any answer reached the client. Once a provider had the request, the
        whole reservation is charged, so hanging up cannot skip the limits."""
        result = self.result
        result.status = status
        if result.provider:
            result.prompt_tokens = result.prompt_estimate
            result.completion_tokens = self.admission.estimate - result.prompt_estimate
            result.tokens_estimated = True

    async def wait_for_admission(self) -> None:
        """The client left while the limiter was admitting; admit finishes anyway, so see how."""
        task = self.admitting
        if self.admission is None and task is not None:
            await asyncio.wait({task})
            if not task.cancelled() and task.exception() is None:
                self.admission = task.result()

    async def close(self) -> None:
        """Release everything this call holds, once the request is over however it ended."""
        try:
            if self.relay is not None:
                await self.relay.aclose()
        finally:
            try:
                if self.opened is not None:
                    await self.opened.stack.aclose()
            finally:
                try:
                    await self.wait_for_admission()
                finally:
                    if self.slot is not None and self.slot.held:
                        if self.admission is None:
                            self.slot.release()
                        else:
                            if self.result.status is None:
                                self.charge_reservation("client_cancelled")
                            self.finish()


def failure_status(exc: GatewayError) -> str:
    if exc.code in ("upstream_timeout", "upstream_rejected", "no_provider_available"):
        return exc.code
    return "upstream_error"


async def handle(call: Call, body: ChatRequest) -> Reply:
    state, key, client_request_id = call.state, call.key, call.client_request_id
    settings = state.settings
    cap = tokens.completion_cap(
        body.max_tokens, body.max_completion_tokens, settings.default_max_tokens
    )
    if cap > settings.max_tokens_cap:
        raise GatewayError(
            400, "invalid_request", f"max_tokens is above the limit of {settings.max_tokens_cap}"
        )
    payload = body.model_dump(exclude_unset=True)
    targets = router.targets_for(
        state.providers, body.model, state.provider_status, router.capabilities_used(payload)
    )
    try:
        prompt_chars = tokens.body_chars(payload)
    except ValueError as exc:
        # Must stop here: further on it would look like the provider's fault and count against it.
        raise GatewayError(
            400, "invalid_request", "the body has a number or a character that JSON cannot carry"
        ) from exc
    estimate = tokens.estimate_request(prompt_chars, cap, body.n or 1)
    if body.max_tokens is None and body.max_completion_tokens is None:
        payload["max_tokens"] = cap
    call.result.prompt_estimate = tokens.chars_to_tokens(prompt_chars)
    try:
        call.slot = state.usage.reserve()
    except GatewayError as exc:
        state.refusals.count(key.id, exc.code)
        state.metrics.refused.labels(exc.code).inc()
        raise
    call.admitting = asyncio.create_task(state.limiter.admit(key, body.user, estimate))
    try:
        call.admission = await asyncio.shield(call.admitting)
    except asyncio.CancelledError:
        raise
    except BaseException as exc:
        if isinstance(exc, GatewayError):
            state.refusals.count(key.id, exc.code)
            state.metrics.refused.labels(exc.code).inc()
            if exc.status == 429:
                state.metrics.rate_limited.labels(exc.code).inc()
        raise
    try:
        if body.stream:
            call.opened = opened = await proxy.open_stream(
                state.http,
                targets,
                payload,
                client_request_id,
                call.result,
                settings.max_tries,
                state.provider_status,
            )
        else:
            answer = await proxy.complete(
                state.http,
                targets,
                payload,
                client_request_id,
                call.result,
                settings.max_tries,
                state.provider_status,
            )
    except GatewayError as exc:
        call.result.status = failure_status(exc)
        raise
    except BaseException as exc:
        cancelled = isinstance(exc, asyncio.CancelledError)
        call.charge_reservation("client_cancelled" if cancelled else "upstream_error")
        raise
    if body.stream:
        call.relay = stream = proxy.relay_stream(
            opened, call.result, settings.stream_max_seconds, state.provider_status
        )
        return Reply(call.headers(), stream=stream)
    call.result.status = "ok"
    remaining = await asyncio.shield(call.finish())
    return Reply(call.headers(remaining), payload=answer)
