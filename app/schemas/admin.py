from datetime import datetime

from pydantic import BaseModel, Field

INT4_MAX = 2_147_483_647  # the limit columns are Postgres integer


class KeyCreate(BaseModel):
    name: str = Field(min_length=1)
    rpm_limit: int = Field(ge=1, le=INT4_MAX)
    tpm_limit: int = Field(ge=1, le=INT4_MAX)
    daily_tokens: int = Field(ge=1, le=INT4_MAX)
    user_rpm_limit: int | None = Field(default=None, ge=1, le=INT4_MAX)


class KeyPatch(BaseModel):
    # Only the fields the client sent are applied, so these defaults are never used. Only
    # user_rpm_limit may be set to null (no per-user limit).
    rpm_limit: int = Field(default=1, ge=1, le=INT4_MAX)
    tpm_limit: int = Field(default=1, ge=1, le=INT4_MAX)
    daily_tokens: int = Field(default=1, ge=1, le=INT4_MAX)
    user_rpm_limit: int | None = Field(default=None, ge=1, le=INT4_MAX)
    active: bool = True


class KeyOut(BaseModel):
    id: str
    name: str
    key_prefix: str
    rpm_limit: int
    tpm_limit: int
    daily_tokens: int
    user_rpm_limit: int | None
    active: bool
    created_at: datetime
    tokens_used_today: int | None = None


class KeyCreated(KeyOut):
    key: str
