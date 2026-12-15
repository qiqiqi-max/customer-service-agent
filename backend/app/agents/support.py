# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import asyncio
import json
from backend.agent_tools import build_openai_tools, build_tool_executor
from backend.app.agents.refund_confirmation import RefundConfirmation
from arkitect.core.component.llm import BaseChatLanguageModel
from arkitect.telemetry.trace import task
from arkitect.types.llm.model import (
    ArkChatCompletionChunk,
    ArkChatRequest,
    ArkChatResponse,
    ArkMessage,
    BotUsage,
)
from backend.config import endpoint_id, language, mock_mode
from contextlib import aclosing
from backend.conversation_store import (
    ConversationAccessError,
    ManagedConversationError,
    attach_conversation_metadata,
    ensure_conversation,
    record_chat_turn,
)
from backend.data import rag
from backend.data.product import get_products
from backend.data.rag import retrieval_knowledge
from fastapi import HTTPException
from backend.llm_provider import (
    is_openai_compatible_provider,
    run_openai_compatible_chat,
    stream_openai_compatible_chat,
)
from backend.mock_agent import make_mock_chat_response, stream_mock_response
from backend.model_connection import current_model_connection, shared_model_context
from backend.observability import elapsed_ms, log_event, monotonic
from backend.sdk_tool_trace import capture_sdk_tool_calls
from backend.tools.tools import register_support_functions, reply_rules, support_functions_for_turn
from typing import AsyncIterable, Union
from backend.utils import get_auth_header
from backend.app.agents import memory
from backend.app.services.traces import Trace
from backend.model_connection import active_provider
from backend.app.core.auth import _managed_conversation
from backend.app.providers.responses import (
    _action_hit_count,
    _append_action_detail,
    _assistant_content,
    _attach_metadata,
    _chunk_content,
    _final_stream_chunk,
    _text_response,
)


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

    provider = "mock" if mock_mode and current_model_connection() is None else active_provider()
    trace = Trace(provider)
    try:
        async with aclosing(_generate(request, ticket_id, conversation_id, account_id, trace)) as replies:
            async for reply in replies:
                trace.model = getattr(reply, "model", None) or trace.model
                if request.stream:
                    if trace.first_token_ms is None and _chunk_content(reply):
                        trace.first_token_ms = elapsed_ms(trace.started)
                    if reply.choices and getattr(reply.choices[0], "finish_reason", None):
                        trace.status = "ok"
                else:
                    trace.status = "ok" if _assistant_content(reply).strip() else "empty"
                yield reply
        if request.stream and trace.first_token_ms is not None:
            trace.status = "ok"
    except Exception:
        trace.status = "error"
        raise
    finally:
        await asyncio.to_thread(trace.save, conversation_id)


async def _generate(request, ticket_id, conversation_id, account_id, trace):
    meta_data = request.metadata or {}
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
        trace.mark("mock", started)
        attach_conversation_metadata(response, conversation_id)
        if ticket_id is None:
            await asyncio.to_thread(record_chat_turn, conversation_id, request, response)
        if request.stream:
            async for chunk in stream_mock_response(response):
                yield chunk
        else:
            yield response
        return

    latest = request.messages[-1].content if request.messages else ""
    functions = support_functions_for_turn(
        meta_data.get("support_functions"), customer_portal=ticket_id is not None,
        text=latest if isinstance(latest, str) else "",
    )
    refund_enabled = "order_refund" in functions
    confirmation = RefundConfirmation.from_messages(account_id, request.messages) if refund_enabled else None
    if refund_enabled and confirmation is None:
        functions.remove("order_refund")
    products = meta_data.get("product_list")
    if products is None:
        products = [*await asyncio.to_thread(get_products)]

    tools, system_prompt = register_support_functions(functions, products, account_id, confirmation=confirmation)
    if refund_enabled and confirmation is None:
        system_prompt += (
            "\n顾客要求办理退款时，请其核对订单号后单独回复「确认退款 订单号」。本轮不能提交申请。"
            if language == "zh" else
            "\nFor refund requests ask the customer to verify the order ID and reply only 'confirm refund ORDER_ID'. "
            "Do not submit a request this turn."
        )
    if ticket_id is not None:
        system_prompt = (
            "你是商家的在线客服。依据商品资料及实际查询结果回答客户。"
            "资料不足时说明情况。客户要求人工服务、退款申请或审批时，请引导点击「转人工」。"
            if language == "zh" else
            "You are the merchant's support agent. Answer with verified knowledge, order and tracking data. "
            "For a refund or a human support request, direct the customer to the handoff button."
        )
        if linked_order := meta_data.get("linked_order_id"):
            system_prompt += "\nLinked order ID verified for this ticket: " + json.dumps(linked_order, ensure_ascii=False)
    if ticket_id or len(request.messages) > memory.WINDOW:
        memory_started = monotonic()
        hint = await asyncio.to_thread(memory.context, account_id, ticket_id, request.messages)
        trace.mark("memory", memory_started, used=bool(hint))
        if hint:
            system_prompt += "\n" + hint
    system_prompt += "\n" + reply_rules(language)
    messages = [ArkMessage(role="system", content=system_prompt)]
    messages.extend(request.messages[-memory.WINDOW:])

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
        trace.mark("retrieval", retrieval_started, hits=_action_hit_count(action_detail), ok=True)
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
        trace.mark("retrieval", retrieval_started, ok=False)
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
        available_tools = build_openai_tools(functions)
        allowed = frozenset(item["function"]["name"] for item in available_tools)
        provider_kwargs = {
            "trace": trace,
            "tools": available_tools,
            "tool_executor": build_tool_executor(account_id, allowed, confirmation=confirmation),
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
        final_usage = None
        final_metadata = None
        recorded = False
        try:
            async with aclosing(
                stream_openai_compatible_chat(provider_messages, **provider_kwargs)
            ) as stream:
                async for item in stream:
                    if isinstance(item, ArkChatResponse):
                        final_response = item
                        final_usage = getattr(item, "bot_usage", None)
                        final_metadata = getattr(item, "metadata", None)
                        continue
                    last_model = getattr(item, "model", None) or last_model
                    _attach_metadata(item, conversation_id)
                    if getattr(item, "bot_usage", None):
                        final_usage = item.bot_usage
                    if getattr(item, "metadata", None):
                        final_metadata = item.metadata
                    content_delta = _chunk_content(item)
                    if content_delta:
                        streamed_text.append(content_delta)
                    yield item

            if final_response is None:
                final_response = _text_response(
                    response_id=None,
                    model=last_model or "openai-compatible",
                    text="".join(streamed_text),
                    bot_usage=final_usage,
                    conversation_id=conversation_id,
                )
            final_response.bot_usage = final_usage
            final_response.metadata = final_metadata or {"conversation_id": conversation_id}
            _append_action_detail(final_response, action_detail)
            attach_conversation_metadata(final_response, conversation_id)
            recorded = True
            await asyncio.to_thread(record_chat_turn, conversation_id, request, final_response)
            yield _final_stream_chunk(final_response)
        finally:
            if not recorded:
                # Client disconnect or provider error: keep the user message and partial reply.
                await asyncio.to_thread(
                    record_chat_turn,
                    conversation_id,
                    request,
                    _text_response(
                        response_id=None,
                        model=last_model or "openai-compatible",
                        text="".join(streamed_text),
                        bot_usage=final_usage,
                        conversation_id=conversation_id,
                    ),
                )
        return

    tools, sdk_tool_action = capture_sdk_tool_calls(tools, trace=trace)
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
            async with aclosing(llm.astream(
                functions=tools,
                additional_system_prompts=[knowledge_prompt],
                extra_headers=get_auth_header(),
                extra_body={"thinking": {"type": "disabled"}},
            )) as stream:
                async for resp in stream:
                    # Only routing metadata goes on text deltas. Knowledge
                    # references and tool traces are emitted once, in the
                    # closing chunk, so clients do not see them repeated.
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
            final_usage = last_bot_usage.model_copy(deep=True) if last_bot_usage else None
            if action_detail:
                if final_usage is None:
                    final_usage = BotUsage(action_details=[action_detail])
                else:
                    final_usage.action_details = [
                        *(final_usage.action_details or []),
                        action_detail,
                    ]
            final_response = _text_response(
                response_id=last_response_id,
                model=last_model,
                text="",
                bot_usage=final_usage,
                conversation_id=conversation_id,
            )
            if sdk_tool_action.tool_details:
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
            trace.mark("model", model_started, ok=completed)
            await asyncio.to_thread(record_chat_turn, conversation_id, request, recorded_response)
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
            trace.mark("model", model_started, ok=resp is not None)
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
    async with shared_model_context(), aclosing(support_chat(request, ticket_id=ticket_id)) as replies:
        async for reply in replies:
            if isinstance(reply, ArkChatResponse):
                return reply
    raise RuntimeError("The agent returned no ticket reply.")
