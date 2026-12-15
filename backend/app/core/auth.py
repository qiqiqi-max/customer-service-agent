# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio
import hashlib
from arkitect.types.llm.model import ArkChatRequest
from arkitect.utils.context import get_headers, set_headers
from backend.config import api_keys, refund_approver_keys
from backend.conversation_store import is_managed_conversation
from backend.staff_login import password_enabled, session_info
from backend.staff_directory import find_staff, is_managed_key
from fastapi import Depends, HTTPException, Header, Query, Request
from backend.staff_access import StaffPrincipal, key_digest, require_account_access
from starlette.datastructures import Headers
from typing import Optional


def session_staff(staff_access, token: str):
    info = session_info(token)
    if not info or not staff_access:
        return None
    identity = bytes.fromhex(info["identity"])
    principal = staff_access.get(identity) or find_staff(identity)
    if not principal or principal.id != info["staff_id"]:
        return None
    return principal, info["must_change"]


async def require_api_key(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    authorization: Optional[str] = Header(default=None),
    request: Request = None,
) -> StaffPrincipal | None:
    token = _request_token(x_api_key, authorization)
    staff_access = getattr(request.app.state, "staff_access", None) if request is not None else None
    if staff_access is not None:
        session = request.headers.get("X-Staff-Session")
        digest = key_digest(token) if token else None
        if session:
            resolved = await asyncio.to_thread(session_staff, staff_access, session)
            if not resolved:
                raise _unauthorized()
            staff, must_change = resolved
            if must_change and request.url.path not in {"/api/auth/me", "/api/auth/password", "/api/auth/logout"}:
                raise HTTPException(403, "请先修改初始密码。")
            request.state.must_change = must_change
            request.state.staff_session = session
        else:
            if digest is None:
                raise _unauthorized()
            if digest in getattr(request.app.state, "customer_access", {}):
                raise _unauthorized()
            staff = staff_access.get(digest)
            if staff is None:
                staff = await asyncio.to_thread(find_staff, digest)
                if staff is not None:
                    request.state.managed_staff_digest = digest
            if staff is None or await asyncio.to_thread(password_enabled, staff.id):
                raise _unauthorized()
        request.state.staff = staff
        # Arkitect can reuse incoming headers for model requests.
        private_headers = {b"x-api-key", b"x-staff-session", b"x-customer-key", b"cookie"}
        bearer = _bearer_token(authorization)
        if bearer:
            bearer_digest = key_digest(bearer)
            if (
                session or bearer_digest == digest
                or bearer_digest in staff_access
                or bearer_digest in getattr(request.app.state, "customer_access", {})
                or await asyncio.to_thread(is_managed_key, bearer_digest)
            ):
                private_headers.add(b"authorization")
        set_headers(Headers(raw=[
            (name, value) for name, value in get_headers().raw if name not in private_headers and not name.startswith(b"x-llm-")
        ]))
        return staff

    if not api_keys and not refund_approver_keys:
        return

    if token in api_keys or token in refund_approver_keys:
        return

    raise _unauthorized()


async def require_refund_approver(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    authorization: Optional[str] = Header(default=None),
    staff: StaffPrincipal | None = Depends(require_api_key),
) -> str | StaffPrincipal:
    """Approve, reject and execute need an approver key once any key is configured.

    With API_KEYS set but REFUND_APPROVER_KEYS empty, refund actions are denied
    rather than falling back to the general keys. Returns the actor recorded on
    the refund request: a key fingerprint, never the key itself.
    """
    if isinstance(staff, StaffPrincipal):
        if staff.can_approve_refunds:
            return staff
        raise _refund_approval_required()

    if not api_keys and not refund_approver_keys:
        return ANONYMOUS_ACTOR

    token = _request_token(x_api_key, authorization)
    if token in refund_approver_keys:
        return _key_fingerprint(token)
    if token in api_keys:
        raise _refund_approval_required()
    raise _unauthorized()


def _refund_approval_required() -> HTTPException:
    return HTTPException(status_code=403, detail={
        "code": "RefundApproverRequired",
        "message": "Refund approval requires a refund approver key.",
    })


def _refund_actor(actor: str | StaffPrincipal, account_id: str) -> str:
    if isinstance(actor, StaffPrincipal):
        require_account_access(actor, account_id)
        return actor.id
    return actor


ANONYMOUS_ACTOR = "anonymous"


def _key_fingerprint(token: str) -> str:
    return "key:" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]


def _request_token(x_api_key: Optional[str], authorization: Optional[str]) -> Optional[str]:
    if not isinstance(x_api_key, str):
        x_api_key = None
    if not isinstance(authorization, str):
        authorization = None
    return x_api_key or _bearer_token(authorization)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail={
            "code": "Unauthorized",
            "message": "A valid API key is required.",
        },
    )


def _bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token.strip()


AccountIdQuery = Query(..., min_length=1, max_length=100)


async def scoped_account_query(
    account_id: str = AccountIdQuery,
    staff: StaffPrincipal | None = Depends(require_api_key),
) -> str:
    require_account_access(staff, account_id)
    return account_id


async def authorize_legacy_chat(http_request: Request, chat: ArkChatRequest) -> None:
    metadata = chat.metadata or {}
    account_id = metadata.get("account_id", "test")
    require_account_access(getattr(http_request.state, "staff", None), account_id)
    conversation_id = metadata.get("conversation_id")
    if isinstance(conversation_id, str) and isinstance(account_id, str) and await asyncio.to_thread(
        is_managed_conversation, conversation_id, account_id,
    ):
        raise _managed_conversation()


def _managed_conversation() -> HTTPException:
    return HTTPException(status_code=409, detail={
        "code": "ManagedConversation",
        "message": "请通过客户对话入口或客服待办处理此工单。",
    })
