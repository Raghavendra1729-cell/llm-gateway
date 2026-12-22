import hmac
from hashlib import sha256
from typing import Annotated

from fastapi import Depends, Header, Request

from app.config import Settings
from app.errors import GatewayError
from app.repositories.keys import ApiKey
from app.services import auth

MIN_ADMIN_KEY_LENGTH = 32
FAILED_ADMIN_LOGINS = 10
FAILED_ADMIN_LOGINS_PER_MINUTE = 1


async def require_key(request: Request, authorization: str | None = Header(None)) -> ApiKey:
    return await auth.authenticate(request.app.state, authorization)


def admin_enabled(settings: Settings) -> bool:
    return len(settings.admin_key) >= MIN_ADMIN_KEY_LENGTH


def client_address(request: Request) -> str:
    if request.app.state.settings.trust_x_forwarded_for:
        # The proxy in front appends the address it saw, so only the last entry is trusted.
        forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
        last = forwarded.split(",")[-1].strip()
        if last:
            return last
    return request.client.host if request.client else "unknown"


def same_secret(sent: str, expected: str) -> bool:
    return hmac.compare_digest(sha256(sent.encode()).digest(), sha256(expected.encode()).digest())


async def require_admin(request: Request, x_admin_key: str | None = Header(None)) -> None:
    settings = request.app.state.settings
    if not admin_enabled(settings):
        raise GatewayError(
            503,
            "admin_disabled",
            f"the admin API is off: ADMIN_KEY is empty or shorter than {MIN_ADMIN_KEY_LENGTH}"
            " characters",
        )
    # One attempt is reserved before the key is looked at and given back when it is right, so
    # parallel wrong keys are each counted and a limited address learns nothing about its key.
    limit = (f"rl:admin:{client_address(request)}", FAILED_ADMIN_LOGINS)
    limiter = request.app.state.limiter
    wait = await limiter.attempt(*limit, FAILED_ADMIN_LOGINS_PER_MINUTE)
    if wait:
        raise GatewayError(
            429,
            "admin_login_limited",
            f"too many failed admin logins from this address, try again in {wait} s",
            {"Retry-After": str(wait)},
        )
    if x_admin_key and same_secret(x_admin_key, settings.admin_key):
        await limiter.attempt(*limit, FAILED_ADMIN_LOGINS_PER_MINUTE, cost=-1)
        return
    raise GatewayError(401, "invalid_api_key", "invalid admin key")


RequireKey = Annotated[ApiKey, Depends(require_key)]
