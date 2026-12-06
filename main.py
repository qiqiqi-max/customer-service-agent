# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio
import hashlib
import json
import os
import time
from contextlib import aclosing
from pathlib import Path
from typing import AsyncIterable, List, Literal, Optional, Union
from uuid import uuid4

from volcenginesdkarkruntime import AsyncArk
import config
from fastapi.middleware.cors import CORSMiddleware
from admin_api import admin_router
from agent_tools import build_openai_tools, build_tool_executor
from audit_store import (
    FAQReviewConflict,
    list_faq_candidates,
    list_quality_reviews,
    list_tool_calls,
    review_faq_candidate,
    save_faq_candidate,
    save_quality_review,
)
from config import api_keys, endpoint_id, language, mock_mode, refund_approver_keys
from database import check_database, check_migration_head, migrate_database, production_database_url
from conversation_store import (
    attach_conversation_metadata,
    ConversationAccessError,
    ManagedConversationError,
    ensure_conversation,
    get_conversation,
    init_db,
    is_managed_conversation,
    list_conversations,
    record_chat_turn,
)
from data import rag
from data.product import get_products
from data.rag import retrieval_knowledge
from data.refunds import RefundError
from faq_privacy import redact_faq_text
from business_services import BusinessServiceError, get_business_service
from fastapi import Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from llm_provider import (
    ModelProviderError,
    is_openai_compatible_provider,
    run_openai_compatible_chat,
    stream_openai_compatible_chat,
)
from model_connection import current_model_connection, provider_catalog, use_model_connection
from proxy_config import normalize_proxy_exclusions
from sdk_tool_trace import capture_sdk_tool_calls
from staff_access import StaffPrincipal, key_digest, parse_customer_access, parse_staff_access, require_account_access
from staff_directory import find_staff, is_managed_key
from ticket_api import ticket_router
from mock_agent import make_mock_chat_response, stream_mock_response
from next_question import next_question_chat
from observability import configure_observability, elapsed_ms, log_event, monotonic
from pydantic import BaseModel, Field
from quality_inspection import quality_inspection_chat
from quality_rules import inspect_quality_text
from summary import summary_chat
from tools.tools import FUNCTION_MAP, register_support_functions
from utils import get_auth_header, get_handler

from arkitect.core.component.bot.server import BotServer
from arkitect.core.component.llm import BaseChatLanguageModel
from arkitect.launcher.runner import (
    get_endpoint_config,
    get_runner,
)
from arkitect.telemetry.trace import task
from arkitect.telemetry.trace.setup import setup_tracing
from arkitect.types.llm.model import (
    ActionDetail,
    ArkChatCompletionChunk,
    ArkChatRequest,
    ArkChatResponse,
    ArkMessage,
    BotUsage,
)
from arkitect.utils.context import (
    get_headers,
    set_headers,
    set_resource_id,
    set_resource_type,
)
from volcenginesdkarkruntime.types.chat.chat_completion import Choice
from volcenginesdkarkruntime.types.chat.chat_completion_chunk import Choice as ChunkChoice

BACKEND_DIR = Path(__file__).resolve().parent
FRONTEND_DIST_DIR = BACKEND_DIR / "frontend" / "dist"
FRONTEND_ASSETS_DIR = FRONTEND_DIST_DIR / "assets"


@task()
async def custom_support_chat(
    request: ArkChatRequest,
) -> AsyncIterable[Union[ArkChatCompletionChunk, ArkChatResponse]]:
    async with aclosing(support_chat(request)) as replies:
        async for reply in replies:
            yield reply


async def support_chat(
    request: ArkChatRequest, ticket_id: str | None = None,
) -> AsyncIterable[Union[ArkChatCompletionChunk, ArkChatResponse]]:
    meta_data = request.metadata if request.metadata else {}
    account_id = meta_data.get("account_id", "test")
    conversation_id = ticket_id
    if conversation_id is None:
        try:
            conversation_id = await asyncio.to_thread(
                ensure_conversation, meta_data.get("conversation_id"), account_id,
            )
        except ManagedConversationError as exc:
            raise _managed_conversation() from exc
        except ConversationAccessError as exc:
            raise HTTPException(
                status_code=403,
                detail={"code": "ConversationAccessDenied", "message": str(exc)},
            ) from exc

    log_event(
        "chat.request",
        account_id=account_id,
        conversation_id=conversation_id,
        provider="mock" if mock_mode else ("openai_compatible" if is_openai_compatible_provider() else "volcengine"),
        stream=request.stream,
        message_count=len(request.messages),
    )

    if mock_mode and current_model_connection() is None:
        started = monotonic()
        response = (await make_mock_chat_response(request, customer_portal=True)
                    if ticket_id is not None else await make_mock_chat_response(request))
        log_event(
            "chat.mock_response",
            account_id=account_id,
            conversation_id=conversation_id,
            duration_ms=elapsed_ms(started),
        )
        attach_conversation_metadata(response, conversation_id)
        if ticket_id is None:
            await asyncio.to_thread(record_chat_turn, conversation_id, request, response)
        if request.stream:
            async for chunk in stream_mock_response(response):
                yield chunk
        else:
            yield response
        return

    functions = meta_data.get(
        "support_functions",
        [*FUNCTION_MAP],
    )
    products = meta_data.get("product_list")
    if products is None:
        products = [*await asyncio.to_thread(get_products)]

    tools, system_prompt = register_support_functions(functions, products, account_id)
    if ticket_id is not None:
        system_prompt = (
            "你是商家的在线客服。依据知识库与订单、物流查询结果回答客户，"
            "资料不足时说明情况。客户要求人工服务、退款申请或审批时，请引导点击「转人工」。"
            "请在对话中直接说明处理结果。"
            if language == "zh" else
            "You are the merchant's support agent. Answer with verified knowledge, order and tracking data. "
            "For a refund or a human support request, direct the customer to the handoff button."
        )
        if linked_order := meta_data.get("linked_order_id"):
            system_prompt += "\nLinked order ID verified for this ticket: " + json.dumps(linked_order, ensure_ascii=False)
    messages = [ArkMessage(role="system", content=system_prompt)]
    messages.extend(request.messages)

    knowledge_prompt = ""
    action_detail = None
    retrieval_started = monotonic()
    try:
        knowledge_prompt, action_detail = await asyncio.to_thread(
            retrieval_knowledge,
            messages,
            {
                "op": "or",
                "conds": [
                    {"op": "must", "field": "account_id", "conds": [account_id]},
                    {
                        "op": "must",
                        "field": "产品名" if language == "zh" else "product_name",
                        "conds": products,
                    },
                ],
            },
        )
        log_event(
            "knowledge.retrieval",
            ok=True,
            provider=rag.config.knowledge_provider,
            account_id=account_id,
            conversation_id=conversation_id,
            duration_ms=elapsed_ms(retrieval_started),
            hit_count=_action_hit_count(action_detail),
        )
    except Exception:
        log_event(
            "knowledge.retrieval",
            level="warning",
            ok=False,
            provider=rag.config.knowledge_provider,
            account_id=account_id,
            conversation_id=conversation_id,
            duration_ms=elapsed_ms(retrieval_started),
        )
        knowledge_prompt = ""

    if is_openai_compatible_provider():
        provider_messages = [*messages]
        if knowledge_prompt:
            provider_messages.append(ArkMessage(role="system", content=knowledge_prompt))
        provider_kwargs = {
            "tools": build_openai_tools(functions),
            "tool_executor": build_tool_executor(
                account_id, frozenset({"order_check", "pack_track"}) if ticket_id is not None else None,
            ),
        }
        if not request.stream:
            response = await run_openai_compatible_chat(provider_messages, **provider_kwargs)
            _append_action_detail(response, action_detail)
            attach_conversation_metadata(response, conversation_id)
            if ticket_id is None:
                await asyncio.to_thread(record_chat_turn, conversation_id, request, response)
            yield response
            return

        streamed_text = []
        last_model = None
        final_response = None
        recorded = False
        try:
            async for item in stream_openai_compatible_chat(provider_messages, **provider_kwargs):
                if isinstance(item, ArkChatResponse):
                    final_response = item
                    continue
                last_model = getattr(item, "model", None) or last_model
                _attach_metadata(item, conversation_id)
                content_delta = _chunk_content(item)
                if content_delta:
                    streamed_text.append(content_delta)
                yield item

            _append_action_detail(final_response, action_detail)
            attach_conversation_metadata(final_response, conversation_id)
            recorded = True
            await asyncio.to_thread(record_chat_turn, conversation_id, request, final_response)
            yield _final_stream_chunk(final_response)
        finally:
            if not recorded:
                # Client disconnect or provider error: keep the user message and partial reply.
                record_chat_turn(
                    conversation_id,
                    request,
                    _text_response(
                        response_id=None,
                        model=last_model or "openai-compatible",
                        text="".join(streamed_text),
                        bot_usage=None,
                        conversation_id=conversation_id,
                    ),
                )
        return

    tools, sdk_tool_action = capture_sdk_tool_calls(tools)
    llm = BaseChatLanguageModel(
        model=endpoint_id,
        messages=messages,
    )

    if request.stream:
        model_started = monotonic()
        streamed_text = []
        last_bot_usage = None
        last_response_id = None
        last_model = endpoint_id
        completed = False
        try:
            async for resp in llm.astream(
                functions=tools,
                additional_system_prompts=[knowledge_prompt],
                extra_headers=get_auth_header(),
                extra_body={"thinking": {"type": "disabled"}},
            ):
                if action_detail:
                    if resp.bot_usage:
                        resp.merge_bot_usages(BotUsage(action_details=[action_detail]))
                    else:
                        resp.bot_usage = BotUsage(action_details=[action_detail])
                _attach_metadata(resp, conversation_id)
                if getattr(resp, "bot_usage", None):
                    last_bot_usage = resp.bot_usage
                if getattr(resp, "id", None):
                    last_response_id = resp.id
                if getattr(resp, "model", None):
                    last_model = resp.model
                content_delta = _chunk_content(resp)
                if content_delta:
                    streamed_text.append(content_delta)
                yield resp
            completed = True
            if sdk_tool_action.tool_details:
                final_response = _text_response(
                    response_id=last_response_id,
                    model=last_model,
                    text="".join(streamed_text),
                    bot_usage=last_bot_usage.model_copy(deep=True) if last_bot_usage else None,
                    conversation_id=conversation_id,
                )
                _append_action_detail(final_response, sdk_tool_action.model_copy(deep=True))
                yield _final_stream_chunk(final_response)
        finally:
            # Runs on normal completion, client disconnect (generator close) and
            # upstream errors, so the user message and any partial reply are kept.
            recorded_response = _text_response(
                response_id=last_response_id,
                model=last_model,
                text="".join(streamed_text),
                bot_usage=last_bot_usage.model_copy(deep=True) if last_bot_usage else None,
                conversation_id=conversation_id,
            )
            if sdk_tool_action.tool_details:
                _append_action_detail(recorded_response, sdk_tool_action.model_copy(deep=True))
            record_chat_turn(conversation_id, request, recorded_response)
            log_event(
                "llm.volcengine_stream",
                level="info" if completed else "warning",
                account_id=account_id,
                conversation_id=conversation_id,
                model=last_model,
                duration_ms=elapsed_ms(model_started),
                output_chars=len("".join(streamed_text)),
                completed=completed,
            )
    else:
        model_started = monotonic()
        resp = None
        try:
            resp = await llm.arun(
                functions=tools,
                additional_system_prompts=[knowledge_prompt],
                extra_headers=get_auth_header(),
                extra_body={"thinking": {"type": "disabled"}},
            )
        finally:
            if ticket_id is None and resp is None and sdk_tool_action.tool_details:
                failed_response = _text_response(
                    response_id=None, model=endpoint_id, text="", bot_usage=None,
                    conversation_id=conversation_id,
                )
                _append_action_detail(failed_response, action_detail)
                _append_action_detail(failed_response, sdk_tool_action.model_copy(deep=True))
                await asyncio.to_thread(record_chat_turn, conversation_id, request, failed_response)
        log_event(
            "llm.volcengine_chat",
            account_id=account_id,
            conversation_id=conversation_id,
            model=getattr(resp, "model", endpoint_id),
            duration_ms=elapsed_ms(model_started),
            output_chars=len(_assistant_content(resp)),
        )
        if action_detail:
            if resp.bot_usage:
                resp.merge_bot_usages(BotUsage(action_details=[action_detail]))
            else:
                resp.bot_usage = BotUsage(action_details=[action_detail])
        if sdk_tool_action.tool_details:
            _append_action_detail(resp, sdk_tool_action.model_copy(deep=True))
        attach_conversation_metadata(resp, conversation_id)
        if ticket_id is None:
            await asyncio.to_thread(record_chat_turn, conversation_id, request, resp)
        yield resp


class Product(BaseModel):
    name: str
    description: str
    cover_image: str


class ProductListResponse(BaseModel):
    products: List[Product]
    total: int


class FAQRequest(BaseModel):
    question: str = Field(..., max_length=100)
    answer: str = Field(..., max_length=500)
    score: int = Field(..., ge=1, le=5)
    account_id: str = Field(..., max_length=100)
    conversation_id: Optional[str] = Field(None, max_length=100)


class FAQReviewRequest(BaseModel):
    account_id: str = Field(..., min_length=1, max_length=100)
    action: Literal["publish", "reject"]
    question: str | None = Field(None, min_length=1, max_length=100)
    answer: str | None = Field(None, min_length=1, max_length=500)


class BusinessChatMessage(BaseModel):
    role: str = Field(..., pattern="^(user|assistant|system|tool)$")
    content: str = Field(..., max_length=4000)


class BusinessChatRequest(BaseModel):
    message: str = Field(..., max_length=4000)
    account_id: str = Field("100000", max_length=100)
    conversation_id: Optional[str] = Field(None, max_length=100)
    support_functions: List[str] = Field(default_factory=lambda: [*FUNCTION_MAP])
    product_list: Optional[List[str]] = None
    history: List[BusinessChatMessage] = Field(default_factory=list)
    model: str = "customer-service-agent"


class QualityCheckRequest(BaseModel):
    content: str = Field(..., max_length=8000)
    keywords: Optional[str] = Field(None, max_length=1000)
    account_id: str = Field("100000", max_length=100)
    conversation_id: Optional[str] = Field(None, max_length=100)
    model: str = "customer-service-agent"


class SummaryRequest(BaseModel):
    messages: List[BusinessChatMessage]
    model: str = "customer-service-agent"


class RefundActionRequest(BaseModel):
    account_id: str = Field(..., min_length=1, max_length=100)


async def require_api_key(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    authorization: Optional[str] = Header(default=None),
    request: Request = None,
) -> StaffPrincipal | None:
    token = _request_token(x_api_key, authorization)
    staff_access = getattr(request.app.state, "staff_access", None) if request is not None else None
    if staff_access is not None:
        if not token:
            raise _unauthorized()
        digest = key_digest(token)
        if digest in getattr(request.app.state, "customer_access", {}):
            raise _unauthorized()
        staff = staff_access.get(digest)
        if staff is None:
            staff = await asyncio.to_thread(find_staff, digest)
        if staff is None:
            raise _unauthorized()
        request.state.staff = staff
        # Arkitect can reuse incoming headers for model requests.
        private_headers = {b"x-api-key"}
        bearer = _bearer_token(authorization)
        if bearer:
            bearer_digest = key_digest(bearer)
            if (
                bearer_digest == digest
                or bearer_digest in staff_access
                or bearer_digest in getattr(request.app.state, "customer_access", {})
                or await asyncio.to_thread(is_managed_key, bearer_digest)
            ):
                private_headers.add(b"authorization")
        set_headers(Headers(raw=[
            (name, value) for name, value in get_headers().raw if name not in private_headers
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


async def list_products():
    products_dict = await asyncio.to_thread(get_products)
    return ProductListResponse(
        products=[Product(**v) for v in products_dict.values()],
        total=len(products_dict),
    )


async def redirect_to_workbench():
    return RedirectResponse("/workbench", status_code=307)


async def workbench_page():
    frontend_index = FRONTEND_DIST_DIR / "index.html"
    if frontend_index.exists():
        return FileResponse(frontend_index)
    return PlainTextResponse(
        "Workbench is not built. Run `npm install && npm run build` in frontend/, "
        "or use the Vite dev server (npm run dev).",
        status_code=503,
    )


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


async def conversations(
    account_id: str = Depends(scoped_account_query),
    limit: int = 20,
    offset: int = 0,
):
    return await asyncio.to_thread(
        list_conversations,
        limit=limit,
        offset=offset,
        account_id=account_id,
    )


async def conversation_detail(
    conversation_id: str,
    account_id: str = Depends(scoped_account_query),
):
    conversation = await asyncio.to_thread(
        get_conversation,
        conversation_id,
        account_id=account_id,
    )
    if not conversation:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "ConversationNotFound",
                "message": f"Conversation not found: {conversation_id}",
            },
        )
    return conversation


async def conversation_tool_calls(
    conversation_id: str,
    account_id: str = Depends(scoped_account_query),
    limit: int = 100,
):
    return {
        "conversation_id": conversation_id,
        "tool_calls": await asyncio.to_thread(
            list_tool_calls,
            conversation_id,
            account_id=account_id,
            limit=limit,
        ),
    }


async def quality_reviews(
    account_id: str = Depends(scoped_account_query),
    conversation_id: Optional[str] = None,
    limit: int = 50,
):
    return {
        "reviews": await asyncio.to_thread(
            list_quality_reviews,
            account_id=account_id,
            conversation_id=conversation_id,
            limit=limit,
        )
    }


async def faq_candidates(
    account_id: str = Depends(scoped_account_query),
    limit: int = Query(50, ge=1, le=100),
    candidate_id: int | None = Query(None, ge=1),
    staff: StaffPrincipal | None = Depends(require_api_key),
):
    return {
        "can_review": staff is None or staff.can_review_faq,
        "candidates": await asyncio.to_thread(
            list_faq_candidates,
            account_id=account_id,
            limit=limit,
            candidate_id=candidate_id,
        ),
    }


async def refund_detail(refund_id: str, account_id: str = Depends(scoped_account_query)):
    try:
        result = await get_business_service().get_refund(account_id, refund_id)
    except BusinessServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    if not result:
        raise HTTPException(status_code=404, detail="Refund request not found")
    return result


async def approve_refund_request(
    refund_id: str,
    payload: RefundActionRequest,
    actor: str | StaffPrincipal = Depends(require_refund_approver),
):
    actor_id = _refund_actor(actor, payload.account_id)
    try:
        return await get_business_service().approve_refund(payload.account_id, refund_id, actor_id)
    except BusinessServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except RefundError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def reject_refund_request(
    refund_id: str,
    payload: RefundActionRequest,
    actor: str | StaffPrincipal = Depends(require_refund_approver),
):
    actor_id = _refund_actor(actor, payload.account_id)
    try:
        return await get_business_service().reject_refund(payload.account_id, refund_id, actor_id)
    except BusinessServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except RefundError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def execute_refund_request(
    refund_id: str,
    payload: RefundActionRequest,
    actor: str | StaffPrincipal = Depends(require_refund_approver),
):
    actor_id = _refund_actor(actor, payload.account_id)
    try:
        return await get_business_service().execute_refund(payload.account_id, refund_id, actor_id)
    except BusinessServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except RefundError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def health_check():
    return {
        "status": "ok",
        "service": "customer-service-agent",
    }


async def readiness_check(request: Request):
    checks = {
        "conversation_store": True,
    }
    errors = {}

    try:
        await asyncio.to_thread(check_database)
    except Exception as exc:
        checks["conversation_store"] = False
        if request.app.state.runtime_environment == "production":
            errors["conversation_store"] = "Database is unavailable."
            log_event("health.readiness_failed", level="warning", error_type=type(exc).__name__)
        else:
            errors["conversation_store"] = str(exc)

    if not all(checks.values()):
        raise HTTPException(
            status_code=503,
            detail={
                "status": "not_ready",
                "checks": checks,
                "errors": errors,
            },
        )

    return {
        "status": "ready",
        "checks": checks,
    }


async def api_products():
    return await list_products()


async def api_model_providers():
    return provider_catalog()


async def api_test_model():
    connection = current_model_connection()
    if connection is None:
        raise HTTPException(status_code=422, detail="请先填写要测试的模型配置。")
    started = monotonic()
    response = await run_openai_compatible_chat(
        [ArkMessage(role="user", content="请只回复 OK，用于验证模型连接。")],
        temperature=0,
    )
    if not _assistant_content(response).strip():
        raise ModelProviderError("模型未返回回复，请检查所选模型是否支持对话。")
    return {"status": "connected", "provider": connection.provider,
            "model": connection.model, "latency_ms": elapsed_ms(started)}


async def api_chat(chat: BusinessChatRequest, staff: StaffPrincipal | None = Depends(require_api_key)):
    require_account_access(staff, chat.account_id)
    metadata = {
        "account_id": chat.account_id,
        "support_functions": chat.support_functions,
        "product_list": chat.product_list or [*await asyncio.to_thread(get_products)],
    }
    if chat.conversation_id:
        metadata["conversation_id"] = chat.conversation_id

    messages = [
        ArkMessage(role=message.role, content=message.content)
        for message in chat.history
    ]
    messages.append(ArkMessage(role="user", content=chat.message))

    request = ArkChatRequest(
        stream=False,
        model=chat.model,
        metadata=metadata,
        messages=messages,
    )
    response = await _run_non_stream_chat(request)
    return _business_chat_response(response)


async def api_save_faq(faq: FAQRequest, staff: StaffPrincipal | None = Depends(require_api_key)):
    require_account_access(staff, faq.account_id)
    question, answer = faq.question, faq.answer
    if faq.conversation_id:
        conversation = await asyncio.to_thread(
            get_conversation,
            faq.conversation_id,
            account_id=faq.account_id,
        )
        if not conversation:
            raise HTTPException(status_code=404, detail="Conversation not found")
        history = list(reversed(conversation.get("messages", [])))
        answer_index = next((i for i, item in enumerate(history) if item["role"] == "assistant" and item["content"].strip()), None)
        if answer_index is None:
            raise HTTPException(status_code=422, detail="会话中没有已完成的问答。")
        answer = history[answer_index]["content"]
        question = next((item["content"] for item in history[answer_index + 1:] if item["role"] == "user" and item["content"].strip()), "")
    question, answer = redact_faq_text(question)[:100], redact_faq_text(answer)[:500]
    if not question or not answer:
        raise HTTPException(status_code=422, detail="问题和答案不能为空。")
    candidate = await asyncio.to_thread(
        save_faq_candidate,
        account_id=faq.account_id,
        conversation_id=faq.conversation_id,
        question=question,
        answer=answer,
        score=faq.score,
    )
    return {"message": "success", "candidate": candidate}


async def api_review_faq(
    candidate_id: int,
    payload: FAQReviewRequest,
    request: Request,
    staff: StaffPrincipal | None = Depends(require_api_key),
):
    require_account_access(staff, payload.account_id)
    if staff is not None:
        if not staff.can_review_faq:
            raise HTTPException(status_code=403, detail="当前客服没有 FAQ 审核权限。")
        reviewer = staff.id
    else:
        token = _request_token(request.headers.get("X-API-Key"), request.headers.get("Authorization"))
        reviewer = _key_fingerprint(token) if token and (api_keys or refund_approver_keys) else ANONYMOUS_ACTOR

    publication = None
    if payload.action == "publish":
        question, answer = (payload.question or "").strip(), (payload.answer or "").strip()
        if not question or not answer:
            raise HTTPException(status_code=422, detail="请确认要发布的问题和答案。")
        publication = (redact_faq_text(question), redact_faq_text(answer))
        if publication != (question, answer):
            raise HTTPException(status_code=422, detail="发布内容包含个人信息，请先脱敏。")
    try:
        candidate = await asyncio.to_thread(
            review_faq_candidate, account_id=payload.account_id, candidate_id=candidate_id,
            reviewer=reviewer, publication=publication,
        )
    except FAQReviewConflict as exc:
        raise HTTPException(status_code=409, detail="该候选已审核，请刷新后查看。") from exc
    if candidate is None:
        raise HTTPException(status_code=404, detail="FAQ 候选不存在。")
    return candidate


async def api_quality_check(payload: QualityCheckRequest, staff: StaffPrincipal | None = Depends(require_api_key)):
    require_account_access(staff, payload.account_id)
    review_content = payload.content
    if payload.conversation_id:
        conversation = await asyncio.to_thread(
            get_conversation,
            payload.conversation_id,
            account_id=payload.account_id,
        )
        if not conversation:
            raise HTTPException(status_code=404, detail="Conversation not found")
        conversation_lines = [
            f"{message['role']}: {message['content']}"
            for message in conversation.get("messages", [])
            if message.get("role") in {"user", "assistant"}
        ]
        if conversation_lines:
            review_content = "\n".join(conversation_lines)

    if payload.conversation_id:
        valid_messages = [
            message for message in review_content.splitlines()
            if message.strip()
        ]
        if not any(line.lower().startswith("user:") for line in valid_messages) or not any(
            line.lower().startswith("assistant:") for line in valid_messages
        ):
            raise HTTPException(
                status_code=400,
                detail="当前会话尚未形成完整的客户提问和客服回复，暂不支持质检。",
            )

    structured_result = inspect_quality_text(review_content, payload.keywords)
    content = (
        f"【客服会话】\n{review_content}\n\n【质检关键词】\n{payload.keywords}"
        if payload.keywords
        else f"【客服会话】\n{review_content}"
    )
    request = ArkChatRequest(
        stream=False,
        model=payload.model,
        messages=[ArkMessage(role="user", content=content)],
    )
    response = await _collect_first_response(quality_inspection_chat, request)
    result_text = _assistant_content(response)
    await asyncio.to_thread(
        save_quality_review,
        account_id=payload.account_id,
        conversation_id=payload.conversation_id,
        content=review_content,
        keywords=payload.keywords,
        result=result_text,
        structured_result=structured_result,
    )
    return {
        "result": result_text,
        "structured_result": structured_result,
        "metadata": response.metadata or {},
        "bot_usage": _bot_usage(response),
    }


async def api_summary(payload: SummaryRequest):
    valid_messages = [
        message for message in payload.messages if message.role in {"user", "assistant"}
    ]
    user_count = sum(message.role == "user" for message in valid_messages)
    assistant_count = sum(message.role == "assistant" for message in valid_messages)
    if user_count == 0 or assistant_count == 0 or min(user_count, assistant_count) == 0:
        raise HTTPException(
            status_code=400,
            detail="至少完成一轮客户提问和客服回复后才能生成会话总结。",
        )
    request = ArkChatRequest(
        stream=False,
        model=payload.model,
        messages=[
            ArkMessage(role=message.role, content=message.content)
            for message in valid_messages
        ],
    )
    response = await _collect_first_response(summary_chat, request)
    return {
        "summary": _assistant_content(response),
        "metadata": response.metadata or {},
        "bot_usage": _bot_usage(response),
    }


async def _run_non_stream_chat(request: ArkChatRequest) -> ArkChatResponse:
    return await _collect_first_response(custom_support_chat, request)


async def generate_ticket_reply(
    account_id: str, ticket_id: str, history: list[dict], order_id: str | None,
) -> ArkChatResponse:
    request = ArkChatRequest(
        model="customer-service-agent",
        messages=[ArkMessage(**message) for message in history],
        stream=False,
        metadata={"account_id": account_id, "conversation_id": ticket_id,
                  "linked_order_id": order_id,
                  "support_functions": ["package_track", "product_description"]},
    )
    async for reply in support_chat(request, ticket_id=ticket_id):
        if isinstance(reply, ArkChatResponse):
            return reply
    raise RuntimeError("The agent returned no ticket reply.")


async def _collect_first_response(runnable, request: ArkChatRequest) -> ArkChatResponse:
    target = getattr(runnable, "__wrapped__", runnable)
    async for item in target(request):
        if isinstance(item, ArkChatResponse):
            return item
    raise HTTPException(
        status_code=502,
        detail={
            "code": "NoChatResponse",
            "message": "The agent did not return a non-stream chat response.",
        },
    )


def _business_chat_response(response: ArkChatResponse) -> dict:
    metadata = response.metadata or {}
    return {
        "conversation_id": metadata.get("conversation_id"),
        "answer": _assistant_content(response),
        "metadata": metadata,
        "bot_usage": _bot_usage(response),
    }


def _assistant_content(response: ArkChatResponse) -> str:
    if not response.choices:
        return ""
    return response.choices[0].message.content or ""


def _bot_usage(response: ArkChatResponse):
    return response.bot_usage.model_dump(mode="json") if response.bot_usage else None


def _append_action_detail(response: ArkChatResponse, action_detail: ActionDetail | None) -> None:
    if not action_detail:
        return
    if not response.bot_usage:
        response.bot_usage = BotUsage(action_details=[action_detail])
    else:
        response.bot_usage.action_details = [
            *(response.bot_usage.action_details or []),
            action_detail,
        ]


def _text_response(
    response_id: Optional[str],
    model: str,
    text: str,
    bot_usage: Optional[BotUsage],
    conversation_id: str,
) -> ArkChatResponse:
    return ArkChatResponse(
        id=response_id or f"stream-{int(time.time() * 1000)}",
        created=int(time.time()),
        model=model,
        object="chat.completion",
        choices=[
            Choice(
                index=0,
                finish_reason="stop",
                message={"role": "assistant", "content": text},
            )
        ],
        bot_usage=bot_usage,
        metadata={"conversation_id": conversation_id},
    )


def _final_stream_chunk(response: ArkChatResponse) -> ArkChatCompletionChunk:
    """Closing chunk that carries tool usage and metadata, like the mock stream's last chunk."""
    return ArkChatCompletionChunk(
        id=response.id,
        created=response.created,
        model=response.model,
        object="chat.completion.chunk",
        choices=[
            ChunkChoice(
                index=0,
                delta={"role": "assistant", "content": ""},
                finish_reason=response.choices[0].finish_reason if response.choices else "stop",
            )
        ],
        bot_usage=response.bot_usage,
        metadata=response.metadata,
    )


def _attach_metadata(response, conversation_id: str):
    metadata = getattr(response, "metadata", None) or {}
    metadata["conversation_id"] = conversation_id
    response.metadata = metadata


def _chunk_content(chunk: ArkChatCompletionChunk) -> str:
    if not chunk.choices:
        return ""
    choice = chunk.choices[0]
    delta = getattr(choice, "delta", None)
    if isinstance(delta, dict):
        return delta.get("content") or ""
    return getattr(delta, "content", "") or ""


def _action_hit_count(action_detail: ActionDetail | None) -> int:
    if not action_detail or not action_detail.tool_details:
        return 0
    total = 0
    for detail in action_detail.tool_details:
        output = getattr(detail, "output", None)
        if isinstance(output, list):
            total += len(output)
        elif output:
            total += 1
    return total


def configure_runtime() -> None:
    configure_observability()
    set_resource_type(os.getenv("RESOURCE_TYPE") or "")
    set_resource_id(os.getenv("RESOURCE_ID") or "")
    setup_tracing(endpoint=os.getenv("TRACE_ENDPOINT"), trace_on=False)


def create_server() -> BotServer:
    profile = config.runtime_environment()
    staff_access = parse_staff_access(os.getenv("STAFF_ACCESS_JSON", ""))
    customer_access = parse_customer_access(os.getenv("CUSTOMER_ACCESS_JSON", ""))
    if profile == "production":
        _validate_production(staff_access)
    if customer_access:
        if staff_access is None:
            raise ValueError("CUSTOMER_ACCESS_JSON requires STAFF_ACCESS_JSON.")
        if customer_access.keys() & staff_access.keys():
            raise ValueError("Customer and staff keys must be different.")
        assigned_accounts = set().union(*(staff.accounts for staff in staff_access.values()))
        if not assigned_accounts.issuperset(customer_access.values()) and not any(
            staff.can_manage for staff in staff_access.values()
        ):
            raise ValueError("Every customer credential must have a staff member assigned to its account.")
    normalize_proxy_exclusions()
    server: BotServer = BotServer(
        runner=get_runner(custom_support_chat),
        health_check_path="/v1/ping",
        endpoint_config=get_endpoint_config(
            "/api/v3/bots/chat/completions", custom_support_chat
        ),
        clients={
            "ark": (
                AsyncArk,
                {
                    "base_url": "https://ark.cn-beijing.volces.com/api/v3"
                    if language == "zh"
                    else "https://ark.ap-southeast.volces.com/api/v3",
                    "region": "cn-beijing" if language == "zh" else "ap-southeast-1",
                },
            ),
        },
    )
    server.app.state.runtime_environment = profile
    if profile == "production":
        # The production frontend and API share an origin.
        server.app.user_middleware = [
            middleware for middleware in server.app.user_middleware if middleware.cls is not CORSMiddleware
        ]
    server.app.state.staff_access = staff_access
    server.app.state.customer_access = customer_access
    server.app.state.ticket_agent = generate_ticket_reply
    server.app.state.ticket_tasks = set()
    # BotServer installs its own unguarded chat routes during construction.
    # Replace them before registering the authenticated application endpoints.
    server.app.router.routes[:] = [
        route for route in server.app.router.routes
        if getattr(route, "path", None) not in server.endpoint_config
    ]
    register_routes(server)
    return server


def _validate_production(staff_access) -> None:
    if not staff_access:
        raise ValueError("Production requires individual staff credentials in STAFF_ACCESS_JSON.")
    if config.mock_mode or config.business_data_provider.strip().lower() == "mock":
        raise ValueError("Production cannot enable mock mode or the mock business provider.")
    production_database_url()


def register_routes(server: BotServer) -> BotServer:
    @server.app.exception_handler(ModelProviderError)
    async def model_error_handler(request: Request, exc: ModelProviderError):
        return JSONResponse(status_code=502, content={
            "detail": {"code": "ModelProviderError", "message": str(exc)},
        })

    @server.app.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or f"req_{uuid4().hex}"
        started = monotonic()
        try:
            response = await call_next(request)
        except Exception as exc:
            log_event(
                "http.request",
                level="error",
                request_id=request_id,
                method=request.method,
                path=request.url.path,
                status_code=500,
                ok=False,
                duration_ms=elapsed_ms(started),
                error_type=exc.__class__.__name__,
                error=str(exc),
            )
            raise
        response.headers["X-Request-ID"] = request_id
        log_event(
            "http.request",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            ok=response.status_code < 500,
            duration_ms=elapsed_ms(started),
        )
        return response

    business_api_dependencies = [Depends(require_api_key)]
    model_api_dependencies = [*business_api_dependencies, Depends(use_model_connection)]
    server.app.add_api_route(
        "/api/llm/providers", api_model_providers, methods=["GET"],
        dependencies=business_api_dependencies,
    )
    server.app.add_api_route(
        "/api/llm/test", api_test_model, methods=["POST"],
        dependencies=model_api_dependencies,
    )
    server.app.add_api_route(
        "/api/v3/bots/chat/completions",
        get_handler(custom_support_chat, authorize=authorize_legacy_chat),
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    server.app.add_api_route("/", redirect_to_workbench, methods=["GET"])
    server.app.add_api_route("/demo", redirect_to_workbench, methods=["GET"])
    server.app.add_api_route("/workbench", workbench_page, methods=["GET"])
    server.app.add_api_route("/customer", workbench_page, methods=["GET"])
    server.app.add_api_route("/health", health_check, methods=["GET"])
    server.app.add_api_route("/ready", readiness_check, methods=["GET"])
    server.app.include_router(ticket_router(require_api_key))
    server.app.include_router(admin_router(require_api_key))
    if FRONTEND_ASSETS_DIR.exists():
        server.app.mount(
            "/assets",
            StaticFiles(directory=FRONTEND_ASSETS_DIR),
            name="frontend-assets",
        )
    server.app.add_api_route(
        "/api/v3/bots/chat/completions/products",
        list_products,
        methods=["GET"],
        response_model=ProductListResponse,
        dependencies=business_api_dependencies,
    )
    server.app.add_api_route(
        "/api/products",
        api_products,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    server.app.add_api_route(
        "/api/chat",
        api_chat,
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    server.app.add_api_route(
        "/api/faqs",
        api_save_faq,
        methods=["POST"],
        dependencies=business_api_dependencies,
    )
    server.app.add_api_route(
        "/api/quality-check",
        api_quality_check,
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    server.app.add_api_route(
        "/api/summary",
        api_summary,
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    server.app.add_api_route(
        "/api/conversations",
        conversations,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    server.app.add_api_route(
        "/api/conversations/{conversation_id}",
        conversation_detail,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    server.app.add_api_route(
        "/api/conversations/{conversation_id}/tool-calls",
        conversation_tool_calls,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    server.app.add_api_route(
        "/api/quality-reviews",
        quality_reviews,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    server.app.add_api_route(
        "/api/faq-candidates",
        faq_candidates,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    server.app.add_api_route(
        "/api/faq-candidates/{candidate_id}/review",
        api_review_faq,
        methods=["POST"],
    )
    server.app.add_api_route(
        "/api/refunds/{refund_id}",
        refund_detail,
        methods=["GET"],
        dependencies=business_api_dependencies,
    )
    # Refund actions authenticate through the handler's require_refund_approver
    # dependency, which also yields the actor recorded on the request.
    server.app.add_api_route(
        "/api/refunds/{refund_id}/approve",
        approve_refund_request,
        methods=["POST"],
    )
    server.app.add_api_route(
        "/api/refunds/{refund_id}/reject",
        reject_refund_request,
        methods=["POST"],
    )
    server.app.add_api_route(
        "/api/refunds/{refund_id}/execute",
        execute_refund_request,
        methods=["POST"],
    )
    server.app.add_api_route(
        "/api/v3/bots/chat/completions/save_faq",
        api_save_faq,
        methods=["POST"],
        dependencies=business_api_dependencies,
    )
    server.app.add_api_route(
        "/api/v3/bots/chat/completions/summary",
        get_handler(summary_chat),
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    server.app.add_api_route(
        "/api/v3/bots/chat/completions/quality_inspection",
        get_handler(quality_inspection_chat),
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    server.app.add_api_route(
        "/api/v3/bots/chat/completions/next_question",
        get_handler(next_question_chat),
        methods=["POST"],
        dependencies=model_api_dependencies,
    )
    return server


def run_server() -> None:
    configure_runtime()
    server = create_server()
    if server.app.state.staff_access is None and not api_keys and not refund_approver_keys:
        log_event(
            "auth.disabled",
            level="warning",
            message="API_KEYS and REFUND_APPROVER_KEYS are empty; business and refund approval endpoints are unauthenticated.",
        )
    if config.runtime_environment() == "production":
        check_migration_head()
    else:
        migrate_database()
    port = os.getenv("_FAAS_RUNTIME_PORT")
    server.run(app=server.app, port=int(port) if port else 8080, host="0.0.0.0")


if __name__ == "__main__":
    run_server()
