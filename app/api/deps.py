import hmac
from typing import Annotated

from fastapi import Depends, Header, Request

from app.errors import GatewayError
from app.repositories.keys import ApiKey
from app.services import auth


async def require_key(request: Request, authorization: str | None = Header(None)) -> ApiKey:
    return await auth.authenticate(request.app.state, authorization)


async def require_admin(request: Request, x_admin_key: str | None = Header(None)) -> None:
    expected = request.app.state.settings.admin_key
    if not expected or not x_admin_key:
        raise GatewayError(401, "invalid_api_key", "admin key required")
    if not hmac.compare_digest(x_admin_key.encode(), expected.encode()):
        raise GatewayError(401, "invalid_api_key", "invalid admin key")


RequireKey = Annotated[ApiKey, Depends(require_key)]
