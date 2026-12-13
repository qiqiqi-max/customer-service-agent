# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the "火山方舟" 原型应用软件自用许可协议

from arkitect.types.llm.model import ArkMessage
from fastapi import Depends, HTTPException
from backend.llm_provider import ModelProviderError, run_openai_compatible_chat
from backend.model_connection import current_model_connection, provider_catalog, use_model_connection
from backend.observability import elapsed_ms, monotonic
from backend.app.core.auth import require_api_key
from backend.app.providers.responses import _assistant_content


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


def register(app):
    business_api_dependencies = [Depends(require_api_key)]
    model_api_dependencies = [*business_api_dependencies, Depends(use_model_connection)]
    app.add_api_route(
        "/api/llm/providers", api_model_providers, methods=["GET"],
        dependencies=business_api_dependencies,
    )
    app.add_api_route(
        "/api/llm/test", api_test_model, methods=["POST"],
        dependencies=model_api_dependencies,
    )
