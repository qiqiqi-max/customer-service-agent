"""Per-request model credentials; never mutate process-wide provider settings."""

import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

import backend.config as config


@dataclass(frozen=True)
class ModelConnection:
    provider: str
    model: str
    api_key: str = field(repr=False)
    base_url: str | None = None


_connection: ContextVar[ModelConnection | None] = ContextVar("model_connection", default=None)
PROVIDER_LABELS = {"volcengine": "火山引擎", "deepseek": "DeepSeek", "zhipu": "智谱"}


CUSTOM_LABEL = "自定义服务商"
_HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PATH = re.compile(r"(?:/[A-Za-z0-9._~-]+)*")


def _normalized_base_url(raw: str) -> str | None:
    raw = raw.strip()
    if not (0 < len(raw) <= 512) or any(not 33 <= ord(char) <= 126 for char in raw):
        return None
    if any(char in raw for char in "\\?#%"):
        return None
    try:
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return None
    if (parsed.scheme != "https" or not _HOST.fullmatch(host)
            or parsed.username is not None or parsed.password is not None
            or host.endswith((".localhost", ".local", ".internal", ".lan", ".home"))
            or port == 0):
        return None
    origin = host if port in (None, 443) else f"{host}:{port}"
    path = parsed.path.rstrip("/")
    if parsed.netloc.lower() not in {origin, f"{host}:443"} or not _PATH.fullmatch(path):
        return None
    if any(part in {".", ".."} for part in path.split("/")):
        return None
    if path.endswith("/chat/completions"):
        path = path[: -len("/chat/completions")]
    return f"https://{origin}{path}"


def allowed_custom_base_urls() -> list[str]:
    # Endpoints are an operator-maintained trust boundary, never registered by a browser.
    return list(dict.fromkeys(
        url for raw in config.custom_llm_base_urls.split(",")
        if (url := _normalized_base_url(raw)) is not None
    ))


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
        ] + [{"id": "custom", "label": CUSTOM_LABEL, "default_model": "",
              "base_urls": allowed_custom_base_urls()}],
    }


def connection_settings(connection: ModelConnection) -> dict:
    # Preconfigured providers keep fixed endpoints; custom endpoints must be allowlisted.
    endpoints = {
        "volcengine": "https://ark.cn-beijing.volces.com/api/v3"
        if config.language == "zh" else "https://ark.ap-southeast.volces.com/api/v3",
        "deepseek": "https://api.deepseek.com",
        "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    }
    if connection.provider == "custom":
        base_url = _normalized_base_url(connection.base_url or "")
        if base_url is None or base_url not in allowed_custom_base_urls():
            raise HTTPException(status_code=422, detail={
                "code": "InvalidModelConfig",
                "message": "\u8be5\u81ea\u5b9a\u4e49\u5730\u5740\u672a\u5728\u540e\u7aef\u5141\u8bb8\u5217\u8868\u4e2d\u3002",
            })
    else:
        base_url = endpoints[connection.provider]
    return {
        "provider": connection.provider,
        "label": CUSTOM_LABEL if connection.provider == "custom" else PROVIDER_LABELS[connection.provider],
        "api_key": connection.api_key,
        "api_key_name": "页面模型 API Key",
        "base_url": base_url,
        "model": connection.model,
    }


async def use_model_connection(request: Request):
    values = [request.headers.get(name) for name in (
        "X-LLM-Provider", "X-LLM-API-Key", "X-LLM-Model", "X-LLM-Base-URL"
    )]
    connection = None
    if any(value is not None for value in values):
        provider, key, model, raw_url = [(value or "").strip() for value in values]
        base_url = None
        message = None
        if provider == "custom":
            base_url = _normalized_base_url(raw_url)
            if base_url is None or base_url not in allowed_custom_base_urls():
                message = "\u8bf7\u9009\u62e9\u540e\u7aef\u5df2\u5141\u8bb8\u7684\u81ea\u5b9a\u4e49\u5730\u5740\u3002"
        elif provider not in PROVIDER_LABELS or values[3] is not None:
            message = "请选择支持的模型服务商。"
        if message is None and (not key or len(key) > 4096 or any(ord(char) < 33 or ord(char) > 126 for char in key)):
            message = "请填写有效的模型 API Key，不能包含空白或控制字符。"
        elif message is None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", model):
            message = "请填写有效的模型或接入点 ID（最多 200 个英文字符）。"
        if message:
            raise HTTPException(status_code=422, detail={"code": "InvalidModelConfig", "message": message})
        connection = ModelConnection(provider=provider, model=model, api_key=key, base_url=base_url)
    token = _connection.set(connection)
    try:
        yield connection
    finally:
        _connection.reset(token)
