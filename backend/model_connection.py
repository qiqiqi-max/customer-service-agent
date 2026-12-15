"""Resolve encrypted team settings or a manager probe for each model invocation."""

import asyncio
import json
import os
import re
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request
from sqlalchemy import delete, insert, select

import backend.config as config
from backend.database import get_engine, shared_model, write_transaction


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
    return list(dict.fromkeys(
        url for raw in config.custom_llm_base_urls.split(",")
        if (url := _normalized_base_url(raw)) is not None
    ))


def manual_urls_enabled() -> bool:
    # A configured list always takes precedence, even if its entries are invalid.
    return (
        config.custom_llm_manual_urls
        and not config.custom_llm_base_urls.strip()
        and config.runtime_environment() == "development"
        and os.getenv("_FAAS_RUNTIME_HOST") == "127.0.0.1"
    )


def _custom_base_url(raw: str) -> str:
    url = _normalized_base_url(raw)
    if url and (manual_urls_enabled() or url in allowed_custom_base_urls()):
        return url
    raise HTTPException(status_code=422, detail={
        "code": "InvalidModelConfig",
        "message": "请填写有效的公网 HTTPS 接口地址。" if not url else "该地址不在后台允许列表中。",
    })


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
              "base_urls": allowed_custom_base_urls(), "allow_manual_url": manual_urls_enabled()}],
    }


def connection_settings(connection: ModelConnection) -> dict:
    # Preconfigured providers keep fixed endpoints.
    endpoints = {
        "volcengine": "https://ark.cn-beijing.volces.com/api/v3"
        if config.language == "zh" else "https://ark.ap-southeast.volces.com/api/v3",
        "deepseek": "https://api.deepseek.com",
        "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    }
    if connection.provider == "custom":
        base_url = _custom_base_url(connection.base_url or "")
    else:
        base_url = endpoints[connection.provider]
    return {
        "provider": connection.provider,
        "label": CUSTOM_LABEL if connection.provider == "custom" else PROVIDER_LABELS[connection.provider],
        "api_key": connection.api_key,
        "api_key_name": "模型 API Key",
        "base_url": base_url,
        "model": connection.model,
    }


def _cipher():
    try:
        return Fernet(os.getenv("MODEL_ENCRYPTION_KEY", "").encode("ascii"))
    except (ValueError, UnicodeError):
        raise HTTPException(503, "请在服务端设置有效的 MODEL_ENCRYPTION_KEY 后重启服务。") from None


def load_shared_model() -> ModelConnection | None:
    with get_engine().connect() as conn:
        encrypted = conn.scalar(select(shared_model.c.encrypted_config).where(shared_model.c.id == 1))
    if not encrypted:
        return None
    try:
        return ModelConnection(**json.loads(_cipher().decrypt(encrypted.encode())))
    except (InvalidToken, ValueError, TypeError):
        raise HTTPException(503, "无法解密统一模型配置，请联系管理员重新配置。") from None


def save_shared_model(connection: ModelConnection | None, actor: str):
    encrypted = _cipher().encrypt(json.dumps(asdict(connection)).encode()).decode() if connection else None
    with write_transaction() as conn:
        conn.execute(delete(shared_model).where(shared_model.c.id == 1))
        if encrypted:
            conn.execute(insert(shared_model).values(
                id=1, encrypted_config=encrypted, updated_by=actor, updated_at=int(time.time()),
            ))


def public_model(connection):
    if not connection:
        return None
    return {"provider": connection.provider, "model": connection.model, "baseUrl": connection.base_url}


@asynccontextmanager
async def shared_model_context():
    token = _connection.set(await asyncio.to_thread(load_shared_model))
    try:
        yield
    finally:
        _connection.reset(token)


async def use_model_connection(request: Request):
    values = [request.headers.get(name) for name in (
        "X-LLM-Provider", "X-LLM-API-Key", "X-LLM-Model", "X-LLM-Base-URL"
    )]
    connection = None
    override = any(value is not None for value in values)
    staff = getattr(request.state, "staff", None)
    if staff and override and (not staff.can_manage or request.url.path not in {"/api/llm/test", "/api/llm/config"}):
        raise HTTPException(403, "工作台统一使用管理员配置的模型。")
    if override:
        provider, key, model, raw_url = [(value or "").strip() for value in values]
        base_url = None
        message = None
        if provider == "custom":
            base_url = _custom_base_url(raw_url)
        elif provider not in PROVIDER_LABELS or values[3] is not None:
            message = "请选择支持的模型服务商。"
        if message is None and (not key or len(key) > 4096 or any(ord(char) < 33 or ord(char) > 126 for char in key)):
            message = "请填写有效的模型 API Key，不能包含空白或控制字符。"
        elif message is None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", model):
            message = "请填写有效的模型或接入点 ID（最多 200 个英文字符）。"
        if message:
            raise HTTPException(status_code=422, detail={"code": "InvalidModelConfig", "message": message})
        connection = ModelConnection(provider=provider, model=model, api_key=key, base_url=base_url)
    elif request.url.path != "/api/llm/config":
        connection = await asyncio.to_thread(load_shared_model)
    token = _connection.set(connection)
    try:
        yield connection
    finally:
        _connection.reset(token)
