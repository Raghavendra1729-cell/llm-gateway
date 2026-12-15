import logging
import re
import secrets
from collections.abc import Awaitable, Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import error_response
from app.logging import request_id_var

log = logging.getLogger(__name__)
VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,64}")


def register_cleanup(scope: Scope, callback: Callable[[], Awaitable[None]]) -> None:
    scope["gateway.cleanup"].append(callback)


class BodyTooLarge(Exception):
    pass


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, max_body_bytes: int):
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        request_id = headers.get("x-request-id", "")
        if not VALID_REQUEST_ID.fullmatch(request_id):
            request_id = f"req_{secrets.token_hex(6)}"
        token = request_id_var.set(request_id)
        scope["gateway.cleanup"] = []
        received = 0
        too_large = False
        response_started = False
        rejected = False

        async def send_with_id(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                message["headers"] = [
                    (k, v) for k, v in message["headers"] if k.lower() != b"x-request-id"
                ]
                message["headers"].append((b"x-request-id", request_id.encode()))
            await send(message)

        async def counting_receive() -> Message:
            nonlocal received, too_large
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    too_large = True
                    raise BodyTooLarge
            return message

        async def reject(status: int, code: str, message: str) -> None:
            nonlocal rejected
            rejected = True
            await error_response(status, code, message)(scope, receive, send_with_id)

        # The app may turn BodyTooLarge into its own error (FastAPI maps body read
        # failures to 400), so its response is replaced with 413 unless it already started.
        async def guarded_send(message: Message) -> None:
            if rejected:
                return
            if too_large and not response_started:
                if message["type"] == "http.response.start":
                    await reject(413, "request_too_large", too_large_message)
                return
            await send_with_id(message)

        too_large_message = f"body larger than {self.max_body_bytes} bytes"
        try:
            length = headers.get("content-length")
            if length is not None and not (length.isascii() and length.isdigit()):
                await reject(400, "invalid_request", "Content-Length is not a valid number")
                return
            if length is not None and int(length) > self.max_body_bytes:
                await reject(413, "request_too_large", too_large_message)
                return
            await self.app(scope, counting_receive, guarded_send)
        except BodyTooLarge:
            if not response_started:
                await reject(413, "request_too_large", too_large_message)
        except Exception:
            log.error("unhandled error", exc_info=True)
            if not response_started:
                await reject(500, "internal_error", "internal server error")
        finally:
            try:
                for callback in scope["gateway.cleanup"]:
                    try:
                        await callback()
                    except Exception:
                        log.error("request cleanup failed", exc_info=True)
            finally:
                request_id_var.reset(token)


DASHBOARD_POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)


def security_headers(path: str) -> list[tuple[bytes, bytes]]:
    headers = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")]
    if path == "/admin" or path.startswith("/admin/"):
        headers.append((b"cache-control", b"no-store"))
    if path == "/dashboard" or path.startswith("/dashboard/"):
        headers.append((b"x-frame-options", b"DENY"))
        headers.append((b"content-security-policy", DASHBOARD_POLICY.encode()))
        if not path.startswith("/dashboard/assets/"):
            # index.html names the hashed bundle, so the browser must ask again after a rebuild
            headers.append((b"cache-control", b"no-cache"))
    return headers


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        extra = security_headers(scope["path"])
        names = {name for name, _ in extra}

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                kept = [(k, v) for k, v in message.get("headers", []) if k.lower() not in names]
                message["headers"] = kept + extra
            await send(message)

        await self.app(scope, receive, send_with_headers)
