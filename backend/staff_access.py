"""Server-side API key bindings for individual customer service staff."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, TypeAdapter, ValidationError


@dataclass(frozen=True)
class StaffPrincipal:
    id: str
    accounts: frozenset[str]
    can_approve_refunds: bool
    can_review_faq: bool
    can_manage: bool = False


AccountId = Annotated[str, StringConstraints(min_length=1, max_length=100, strip_whitespace=True)]


class _StaffCredential(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._@:-]{0,99}$")
    api_key: SecretStr = Field(min_length=1)
    accounts: list[AccountId] = Field(min_length=1)
    can_approve_refunds: bool = False
    can_review_faq: bool = False
    can_manage: bool = False


class _CustomerCredential(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    account_id: AccountId
    api_key: SecretStr = Field(min_length=1)


def key_digest(token: str) -> bytes:
    return sha256(token.encode("utf-8")).digest()


def parse_staff_access(raw: str) -> dict[bytes, StaffPrincipal] | None:
    if raw == "":
        return None
    try:
        entries = TypeAdapter(list[_StaffCredential]).validate_json(raw)
    except ValidationError:
        raise ValueError("STAFF_ACCESS_JSON must contain valid staff credentials and account scopes.") from None

    if not entries:
        raise ValueError("STAFF_ACCESS_JSON must contain at least one staff credential.")
    if len({entry.id for entry in entries}) != len(entries):
        raise ValueError("STAFF_ACCESS_JSON must use unique staff IDs.")
    result = {}
    for entry in entries:
        token = entry.api_key.get_secret_value()
        digest = key_digest(token)
        if not token.isascii() or any(char.isspace() or not char.isprintable() for char in token) or digest in result:
            raise ValueError("STAFF_ACCESS_JSON must use unique API keys with printable ASCII and no whitespace.")
        result[digest] = StaffPrincipal(
            entry.id, frozenset(entry.accounts), entry.can_approve_refunds, entry.can_review_faq, entry.can_manage,
        )
    return result


def parse_customer_access(raw: str) -> dict[bytes, str]:
    if not raw:
        return {}
    try:
        credentials = TypeAdapter(list[_CustomerCredential]).validate_json(raw)
    except ValidationError:
        raise ValueError("CUSTOMER_ACCESS_JSON must contain customer account IDs and keys.") from None
    result = {}
    for entry in credentials:
        token = entry.api_key.get_secret_value()
        digest = key_digest(token)
        if not token.isascii() or any(char.isspace() or not char.isprintable() for char in token) or digest in result:
            raise ValueError("CUSTOMER_ACCESS_JSON must use unique API keys with printable ASCII and no whitespace.")
        result[digest] = entry.account_id
    return result


def require_account_access(staff: StaffPrincipal | None, account_id: str) -> None:
    if isinstance(staff, StaffPrincipal) and (
        not isinstance(account_id, str) or account_id not in staff.accounts
    ):
        raise HTTPException(status_code=403, detail={
            "code": "AccountAccessDenied",
            "message": "当前客服无权访问该客户账号。",
        })
