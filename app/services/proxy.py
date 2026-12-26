import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass

import httpx

from app.clients import provider
from app.config import Target
from app.errors import GatewayError
from app.services import sse, tokens
from app.services.router import no_provider_available
from app.services.status import ProviderStatus
from app.services.usage import CallRecord

log = logging.getLogger(__name__)


def kind_of(status: int | None) -> str:
    if status == 429:
        return "busy"
    if status in (401, 402, 403):
        return "credentials"
    if status == 404:
        return "not_found"
    if status is not None and status < 500:
        return "rejected"
    return "fault"


# What the breaker does for each kind of provider failure. failure_error below says what the
# caller gets for the same kinds.
BREAKER_ACTION = {
    "pool_full": ProviderStatus.release,
    "busy": ProviderStatus.release,
    "credentials": ProviderStatus.rejected_credentials,
    "not_found": ProviderStatus.release,
    "rejected": ProviderStatus.release,
    "fault": ProviderStatus.failed,
}


class TargetFailed(Exception):
    def __init__(
        self,
        reason: str,
        *,
        status: int | None = None,
        retry_after: str | None = None,
        timeout: bool = False,
        kind: str | None = None,
    ):
        super().__init__(reason)
        self.status = status
        self.retry_after = retry_after
        self.timeout = timeout
        self.kind = kind or kind_of(status)


@dataclass
class OpenStream:
    stack: AsyncExitStack
    events: AsyncIterator[str]
    first: str


def upstream_body(body: dict, target: Target, stream: bool) -> dict:
    out = dict(body, model=target.model)
    if stream:
        out["stream_options"] = {**(body.get("stream_options") or {}), "include_usage": True}
    return out


def check_status(target: Target, response: httpx.Response) -> None:
    status = response.status_code
    if status < 400:
        return
    if status in (401, 402, 403):
        log.error("provider rejected our credentials", extra={"provider": target.provider})
    elif status == 404:
        log.error(
            "provider does not know our model or url",
            extra={"provider": target.provider, "model": target.model},
        )
    raise TargetFailed(
        f"status {status}", status=status, retry_after=response.headers.get("retry-after")
    )


def as_target_failure(exc: BaseException) -> BaseException:
    if isinstance(exc, httpx.PoolTimeout):
        # Our own limit on connections to this provider. The provider never saw the request.
        return TargetFailed("no free connection", kind="pool_full")
    if isinstance(exc, TimeoutError | httpx.TimeoutException):
        return TargetFailed("timeout", timeout=True)
    if isinstance(exc, httpx.HTTPError):
        return TargetFailed(type(exc).__name__)
    return exc


def failure_error(last: TargetFailed) -> GatewayError:
    if last.kind == "pool_full":
        return no_provider_available("every connection to the provider is in use, try again")
    if last.kind == "rejected":
        return GatewayError(last.status, "upstream_rejected", "the provider rejected the request")
    if last.kind == "busy":
        return GatewayError(
            429,
            "rate_limit_exceeded",
            "the provider is rate limiting us",
            {"Retry-After": last.retry_after or "5"},
        )
    if last.timeout:
        return GatewayError(504, "upstream_timeout", "the provider did not answer in time")
    return GatewayError(502, "upstream_error", "the provider failed")


def report_failure(status: ProviderStatus, name: str, generation: int, exc: TargetFailed) -> None:
    BREAKER_ACTION[exc.kind](status, name, generation)


async def first_working[T](
    targets: list[Target],
    attempt: Callable[[Target], Awaitable[T]],
    result: CallRecord,
    max_tries: int,
    status: ProviderStatus,
) -> T:
    last = None
    previous = None
    attempts = 0
    for target in targets:
        if attempts == max_tries:
            break
        generation = status.begin(target.provider)
        if generation is None:
            continue
        attempts += 1
        if previous:
            status.failover(previous, target.provider)
            result.failovers += 1
        result.provider, result.model = target.provider, target.model
        result.generation = generation
        began = time.monotonic()
        try:
            value = await attempt(target)
        except TargetFailed as exc:
            report_failure(status, target.provider, generation, exc)
            last, previous = exc, target.provider
            log.warning(
                "upstream attempt failed", extra={"provider": target.provider, "reason": str(exc)}
            )
            continue
        except BaseException:
            status.release(target.provider, generation)
            raise
        finally:
            result.upstream_s += time.monotonic() - began
        return value
    if last is None:
        raise no_provider_available()
    raise failure_error(last)


PROVIDER_FAULTS = {
    "server_error",
    "internal_error",
    "api_error",
    "overloaded",
    "overloaded_error",
    "service_unavailable",
    "timeout",
}


def check_error(error: object) -> None:
    """A 200 that carries an error. Only a provider-side fault may fail over and count against
    the breaker; anything else (bad parameters, context too long, content filter) was caused by
    the request, so it fails over like a provider 4xx, without counting against the breaker."""
    if not error:
        return
    fields = error if isinstance(error, dict) else {}
    labels = {str(fields.get(name, "")).lower() for name in ("type", "code")}
    status = fields.get("status", fields.get("code"))
    if labels & PROVIDER_FAULTS or (isinstance(status, int) and status >= 500):
        raise TargetFailed("provider error in a 200 answer")
    raise TargetFailed("request rejected in a 200 answer", status=400)


async def complete(
    client: httpx.AsyncClient,
    targets: list[Target],
    body: dict,
    request_id: str,
    result: CallRecord,
    max_tries: int,
    status: ProviderStatus,
) -> dict:
    async def attempt(target: Target) -> dict:
        try:
            # httpx only limits the wait between two reads, so a slow drip needs a total as well.
            async with asyncio.timeout(target.config.timeout_s):
                response = await provider.post_json(
                    client, target, upstream_body(body, target, False), request_id
                )
            check_status(target, response)
            payload = response.json()
        except (httpx.HTTPError, TimeoutError) as exc:
            raise as_target_failure(exc) from exc
        except ValueError as exc:
            raise TargetFailed("bad json") from exc
        if not isinstance(payload, dict):
            raise TargetFailed("bad json")
        check_error(payload.get("error"))
        return payload

    payload = await first_working(targets, attempt, result, max_tries, status)
    status.succeeded(result.provider, result.generation)
    result.ttft_ms = result.elapsed_ms()
    numbers = tokens.usage_numbers(payload.get("usage"))
    if numbers:
        result.prompt_tokens, result.completion_tokens = numbers
    else:
        result.prompt_tokens = result.prompt_estimate
        result.completion_tokens = tokens.chars_to_tokens(tokens.output_chars(payload, "message"))
        result.tokens_estimated = True
    return payload


async def open_stream(
    client: httpx.AsyncClient,
    targets: list[Target],
    body: dict,
    request_id: str,
    result: CallRecord,
    max_tries: int,
    status: ProviderStatus,
) -> OpenStream:
    async def attempt(target: Target) -> OpenStream:
        stack = AsyncExitStack()
        try:
            async with asyncio.timeout(target.config.first_token_timeout_s):
                response = await stack.enter_async_context(
                    provider.open_stream(
                        client, target, upstream_body(body, target, True), request_id
                    )
                )
                check_status(target, response)
                events = sse.data_events(response.aiter_lines())
                try:
                    first = await anext(events)
                except StopAsyncIteration:
                    raise TargetFailed("empty stream") from None
            if first == "[DONE]":
                raise TargetFailed("empty stream")
            check_error(sse.read_chunk(first)[2])
            return OpenStream(stack, events, first)
        except BaseException as exc:
            await stack.aclose()
            mapped = as_target_failure(exc)
            if mapped is exc:
                raise
            raise mapped from exc

    opened = await first_working(targets, attempt, result, max_tries, status)
    # A first chunk proves nothing yet: relay_stream reports the outcome when the stream ends.
    # Until then the half-open trial stays taken, and closing the stack gives it back.
    opened.stack.callback(status.release, result.provider, result.generation)
    return opened


class StreamEnded(Exception):
    pass


def error_event(message: str) -> bytes:
    error = {"message": message, "type": "upstream_error", "code": "upstream_error"}
    return sse.event_bytes(json.dumps({"error": error}))


async def relay_stream(
    opened: OpenStream,
    result: CallRecord,
    max_seconds: float,
    providers: ProviderStatus,
) -> AsyncIterator[bytes]:
    deadline = time.monotonic() + max_seconds
    chars = 0
    usage = None
    status = "stream_error"
    try:
        async with opened.stack:
            data = opened.first
            while True:
                piece, found, error = sse.read_chunk(data)
                check_error(error)
                chars += piece
                if piece and result.ttft_ms is None:
                    result.ttft_ms = result.elapsed_ms()
                usage = found or usage
                yield sse.event_bytes(data)
                if data == "[DONE]":
                    status = "ok"
                    providers.succeeded(result.provider, result.generation)
                    break
                began = time.monotonic()
                try:
                    data = await asyncio.wait_for(anext(opened.events), deadline - began)
                except StopAsyncIteration:
                    raise StreamEnded from None
                finally:
                    result.upstream_s += time.monotonic() - began
    except (TimeoutError, httpx.HTTPError, StreamEnded, TargetFailed) as exc:
        # Our own time limit, or an error event the request caused, does not count against it.
        caused_by_request = isinstance(exc, TargetFailed) and exc.kind != "fault"
        if not isinstance(exc, TimeoutError) and not caused_by_request:
            providers.failed(result.provider, result.generation)
        log.warning("stream failed", extra={"reason": str(exc) or type(exc).__name__})
        yield error_event("the provider stream failed")
        yield sse.event_bytes("[DONE]")
    except (asyncio.CancelledError, GeneratorExit):
        status = "client_cancelled"
        raise
    finally:
        result.status = status
        if usage:
            result.prompt_tokens, result.completion_tokens = usage
        else:
            result.prompt_tokens = result.prompt_estimate
            result.completion_tokens = tokens.chars_to_tokens(chars)
            result.tokens_estimated = True
