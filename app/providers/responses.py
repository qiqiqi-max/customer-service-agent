# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

import time
from arkitect.types.llm.model import ActionDetail, ArkChatCompletionChunk, ArkChatResponse, BotUsage
from typing import Optional
from volcenginesdkarkruntime.types.chat.chat_completion import Choice
from volcenginesdkarkruntime.types.chat.chat_completion_chunk import Choice as ChunkChoice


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
