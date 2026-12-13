"""Per-request model credentials; never mutate process-wide provider settings."""

import re
from contextvars import ContextVar
from dataclasses import dataclass, field

from fastapi import HTTPException, Request

import backend.config as config


@dataclass(frozen=True)
class ModelConnection:
    provider: str
    model: str
    api_key: str = field(repr=False)


_connection: ContextVar[ModelConnection | None] = ContextVar("model_connection", default=None)
PROVIDER_LABELS = {"volcengine": "火山引擎", "deepseek": "DeepSeek", "zhipu": "智谱"}


def current_model_connection() -> ModelConnection | None:
    return _connection.get()


def active_provider() -> str:
    connection = current_model_connection()
    return connection.provider if connection else config.llm_provider


def provider_catalog() -> dict:
    defaults = {
        "volcengine": config.endpoint_id,
        "deepseek": config.deepseek_model,
        "zhipu": config.zhipu_model,
    }
    return {
        "default_provider": config.llm_provider if config.llm_provider in PROVIDER_LABELS else "volcengine",
        "providers": [
            {"id": name, "label": label, "default_model": defaults[name]}
            for name, label in PROVIDER_LABELS.items()
        ],
    }


def connection_settings(connection: ModelConnection) -> dict:
    # Browser-supplied credentials can only be sent to these official origins.
    endpoints = {
        "volcengine": "https://ark.cn-beijing.volces.com/api/v3"
        if config.language == "zh" else "https://ark.ap-southeast.volces.com/api/v3",
        "deepseek": "https://api.deepseek.com",
        "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    }
    return {
        "provider": connection.provider,
        "label": PROVIDER_LABELS[connection.provider],
        "api_key": connection.api_key,
        "api_key_name": "页面模型 API Key",
        "base_url": endpoints[connection.provider],
        "model": connection.model,
    }


async def use_model_connection(request: Request):
    values = [request.headers.get(name) for name in ("X-LLM-Provider", "X-LLM-API-Key", "X-LLM-Model")]
    connection = None
    if any(value is not None for value in values):
        provider, key, model = [(value or "").strip() for value in values]
        message = None
        if provider not in PROVIDER_LABELS:
            message = "请选择支持的模型服务商。"
        elif not key or len(key) > 4096 or any(ord(char) < 33 or ord(char) > 126 for char in key):
            message = "请填写有效的模型 API Key，不能包含空白或控制字符。"
        elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", model):
            message = "请填写有效的模型或接入点 ID（最多 200 个英文字符）。"
        if message:
            raise HTTPException(status_code=422, detail={"code": "InvalidModelConfig", "message": message})
        connection = ModelConnection(provider=provider, model=model, api_key=key)
    token = _connection.set(connection)
    try:
        yield connection
    finally:
        _connection.reset(token)
