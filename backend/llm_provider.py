import asyncio
import http.client
import ipaddress
import json
import socket
import time
import urllib.error
import urllib.request
from typing import AsyncIterator, Iterable
from uuid import uuid4

import backend.config as config
from backend.agent_tools import tool_detail_from_call, tool_result_message
from arkitect.core.errors import APIException
from arkitect.types.llm.model import (
    ActionDetail,
    ArkChatCompletionChunk,
    ArkChatResponse,
    ArkMessage,
    BotUsage,
)
from backend.observability import elapsed_ms, log_event, monotonic
from backend.model_connection import active_provider, connection_settings, current_model_connection, manual_urls_enabled
from volcenginesdkarkruntime.types.chat.chat_completion import Choice
from volcenginesdkarkruntime.types.chat.chat_completion_chunk import Choice as ChunkChoice


OPENAI_COMPATIBLE_PROVIDERS = {"deepseek", "zhipu", "openai_compatible"}


def is_openai_compatible_provider() -> bool:
    return current_model_connection() is not None or config.llm_provider in OPENAI_COMPATIBLE_PROVIDERS


class ModelProviderError(APIException):
    """An upstream failure with a message safe for the UI and application logs."""

    def __init__(self, message: str):
        self.safe_message = message
        super().__init__(message, code="ModelProviderError", http_code=502, error_type="BadGateway")

    def __str__(self) -> str:
        return self.safe_message


async def _invoke_tool(executor, call, trace):
    started = monotonic()
    ok = False
    try:
        result = await executor(call)
        ok = not (isinstance(result, dict) and result.get("error"))
        return result
    finally:
        if trace:
            trace.tool((call.get("function") or {}).get("name", ""), started, ok)


async def run_openai_compatible_chat(
    messages: Iterable[ArkMessage | dict],
    model: str | None = None,
    temperature: float = 0.3,
    tools: list[dict] | None = None,
    tool_executor=None,
    max_tool_rounds: int = 3,
    trace=None,
) -> ArkChatResponse:
    settings = _provider_settings()
    provider_messages = list(messages)
    tool_details = []
    selected_model = model or settings["model"]
    total_started = monotonic()

    for round_index in range(max_tool_rounds + 1):
        round_started = monotonic()
        try:
            payload = await asyncio.to_thread(
                _post_chat_completion,
                provider_messages,
                selected_model,
                temperature,
                settings,
                tools,
            )
        except Exception as exc:
            if trace:
                trace.mark("model", round_started, ok=False)
                trace.usage(None)
            log_event(
                "llm.openai_compatible_round",
                level="error",
                ok=False,
                provider=active_provider(),
                model=selected_model,
                round=round_index,
                duration_ms=elapsed_ms(round_started),
                error_type=exc.__class__.__name__,
            )
            raise
        if trace:
            trace.mark("model", round_started, ok=True)
            trace.usage(payload.get("usage"))
        tool_calls = _extract_tool_calls(payload)
        log_event(
            "llm.openai_compatible_round",
            ok=True,
            provider=active_provider(),
            model=selected_model,
            round=round_index,
            duration_ms=elapsed_ms(round_started),
            tool_call_count=len(tool_calls),
        )
        if not tool_calls or not tools or not tool_executor:
            break

        provider_messages.append(_assistant_tool_call_message(payload))
        for tool_call in tool_calls:
            output = await _invoke_tool(tool_executor, tool_call, trace)
            tool_details.append(tool_detail_from_call(tool_call, output))
            provider_messages.append(tool_result_message(tool_call, output))

    content = _extract_content(payload)
    response = _make_response(content, payload)
    response.bot_usage = _tool_usage(tool_details)
    log_event(
        "llm.openai_compatible_complete",
        provider=active_provider(),
        model=selected_model,
        duration_ms=elapsed_ms(total_started),
        tool_call_count=len(tool_details),
        output_chars=len(content),
    )
    return response


async def stream_openai_compatible_chat(
    messages: Iterable[ArkMessage | dict],
    model: str | None = None,
    temperature: float = 0.3,
    tools: list[dict] | None = None,
    tool_executor=None,
    max_tool_rounds: int = 3,
    trace=None,
) -> AsyncIterator[ArkChatCompletionChunk | ArkChatResponse]:
    """Stream content chunks as the provider produces them.

    Tool-call rounds are resolved between streamed rounds. The last item is a full
    ArkChatResponse whose content is everything streamed, with tool usage attached.
    """
    settings = _provider_settings()
    provider_messages = list(messages)
    tool_details = []
    selected_model = model or settings["model"]
    total_started = monotonic()
    stream_id = ""
    created = int(time.time())
    streamed = []
    finish_reason = "stop"

    for round_index in range(max_tool_rounds + 1):
        round_started = monotonic()
        round_content = []
        pending_calls: dict[int, dict] = {}
        usage = None
        response = await asyncio.to_thread(
            _open_chat_stream,
            provider_messages,
            selected_model,
            temperature,
            settings,
            tools,
        )
        try:
            async for event in _iter_stream_events(response):
                usage = event.get("usage") or usage
                stream_id = stream_id or event.get("id") or f"{active_provider()}-{uuid4().hex}"
                created = event.get("created") or created
                selected_model = event.get("model") or selected_model
                choices = event.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                delta = choice.get("delta") or {}
                _merge_tool_call_deltas(pending_calls, delta.get("tool_calls") or [])
                if choice.get("finish_reason"):
                    finish_reason = _normalize_finish_reason(choice["finish_reason"])
                text = delta.get("content") or ""
                if text:
                    round_content.append(text)
                    streamed.append(text)
                    yield _make_chunk(stream_id, created, selected_model, text)
        finally:
            # Closing a streaming response can block on the socket; keep it off
            # the event loop so completion/failure paths cannot stall the app.
            await asyncio.to_thread(response.close)

        if trace:
            trace.mark("model", round_started, ok=True)
            trace.usage(usage)
        tool_calls = [pending_calls[index] for index in sorted(pending_calls)]
        log_event(
            "llm.openai_compatible_stream_round",
            ok=True,
            provider=active_provider(),
            model=selected_model,
            round=round_index,
            duration_ms=elapsed_ms(round_started),
            tool_call_count=len(tool_calls),
        )
        if not tool_calls or not tools or not tool_executor:
            break

        # A provider can send [DONE] even when the last tool arguments were
        # truncated. Validate the entire round before executing its first call.
        for call in tool_calls:
            function = call["function"]
            try:
                args = json.loads(function["arguments"] or "{}")
            except (TypeError, ValueError) as exc:
                raise ModelProviderError("模型返回的工具参数不完整。") from exc
            if not isinstance(args, dict) or not isinstance(function["name"], str) or not function["name"].strip():
                raise ModelProviderError("模型返回的工具参数不完整。")
        provider_messages.append(
            {"role": "assistant", "content": "".join(round_content), "tool_calls": tool_calls}
        )
        for tool_call in tool_calls:
            output = await _invoke_tool(tool_executor, tool_call, trace)
            tool_details.append(tool_detail_from_call(tool_call, output))
            provider_messages.append(tool_result_message(tool_call, output))

    content = "".join(streamed)
    response = _make_response(
        content,
        {
            "id": stream_id or f"{active_provider()}-{uuid4().hex}",
            "created": created,
            "model": selected_model,
            "choices": [{"finish_reason": finish_reason}],
        },
    )
    response.bot_usage = _tool_usage(tool_details)
    log_event(
        "llm.openai_compatible_stream_complete",
        provider=active_provider(),
        model=selected_model,
        duration_ms=elapsed_ms(total_started),
        tool_call_count=len(tool_details),
        output_chars=len(content),
    )
    yield response


def _make_chunk(
    chunk_id: str,
    created: int,
    model: str,
    content: str,
    finish_reason: str | None = None,
) -> ArkChatCompletionChunk:
    return ArkChatCompletionChunk(
        id=chunk_id,
        created=created,
        model=model,
        object="chat.completion.chunk",
        choices=[
            ChunkChoice(
                index=0,
                delta={"role": "assistant", "content": content},
                finish_reason=finish_reason,
            )
        ],
    )


_FINISH_REASONS = {"stop", "length", "tool_calls", "content_filter", "function_call"}


def _normalize_finish_reason(value: str | None) -> str:
    # Zhipu reports "sensitive" for filtered output; Choice only accepts the OpenAI set.
    if value == "sensitive":
        return "content_filter"
    return value if value in _FINISH_REASONS else "stop"


def _build_chat_request(
    messages: list[ArkMessage | dict],
    model: str,
    temperature: float,
    settings: dict,
    tools: list[dict] | None,
    stream: bool,
) -> urllib.request.Request:
    if not settings["api_key"]:
        raise ValueError(
            f"{settings['api_key_name']} is required when LLM_PROVIDER={config.llm_provider}."
        )

    body = {
        "model": model,
        "messages": [_to_openai_message(message) for message in messages],
        "temperature": temperature,
        "stream": stream,
    }
    if settings.get("provider") == "volcengine":
        body["thinking"] = {"type": "disabled"}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    return urllib.request.Request(
        _chat_completions_url(settings["base_url"]),
        data=data,
        headers={
            "Authorization": f"Bearer {settings['api_key']}",
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "text/event-stream" if stream else "application/json",
        },
        method="POST",
    )


class _NoProviderRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _connect_public(address, timeout, source_address):
    # Resolve once, then connect to a checked numeric address. HTTPS still verifies
    # the certificate against the original hostname and sends that name in SNI.
    host, port = address
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    targets = [ipaddress.ip_address(info[4][0]) for info in addresses]
    if not targets or any(
        not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_link_local
        or (ip.version == 6 and (ip.is_site_local or ip.ipv4_mapped or ip.sixtofour or ip.teredo))
        for ip in targets
    ):
        raise ModelProviderError("自定义接口必须解析到公网地址。")
    for ip in targets:
        try:
            return socket.create_connection((str(ip), port), timeout, source_address)
        except OSError as exc:
            last_error = exc
    raise last_error


class _PublicHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_public


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PublicHTTPSConnection, req)


def _open_provider_request(request, settings):
    if settings.get("provider") != "custom":
        return urllib.request.urlopen(request, timeout=60)
    # Neither mode follows redirects or inherits proxy routing.
    handlers = [urllib.request.ProxyHandler({}), _NoProviderRedirect()]
    if manual_urls_enabled():
        handlers.append(_PublicHTTPSHandler())
    opener = urllib.request.build_opener(*handlers)
    return opener.open(request, timeout=60)


def _post_chat_completion(
    messages: list[ArkMessage | dict],
    model: str,
    temperature: float,
    settings: dict,
    tools: list[dict] | None = None,
) -> dict:
    request = _build_chat_request(messages, model, temperature, settings, tools, stream=False)
    try:
        with _open_provider_request(request, settings) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise _http_error(settings, exc) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise ModelProviderError("无法连接模型服务，请稍后重试。") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModelProviderError("模型服务返回了无法解析的响应。") from exc
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ModelProviderError("模型服务未返回有效的对话结果。")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise ModelProviderError("模型服务未返回有效的对话结果。")
    content, calls = message.get("content"), message.get("tool_calls")
    if content is not None and not isinstance(content, str):
        raise ModelProviderError("模型服务返回了无效的回复内容。")
    if calls is not None and not isinstance(calls, list):
        raise ModelProviderError("模型服务返回了无效的工具调用。")
    for call in calls or []:
        function = call.get("function") if isinstance(call, dict) else None
        if not isinstance(function, dict) or not (
            isinstance(call.get("id"), str) and isinstance(function.get("name"), str)
            and isinstance(function.get("arguments"), (str, dict))
        ):
            raise ModelProviderError("模型服务返回了无效的工具调用。")
    if content is None and not calls:
        raise ModelProviderError("模型服务未返回有效的对话结果。")
    _validate_response_metadata(payload)
    return payload


def _open_chat_stream(
    messages: list[ArkMessage | dict],
    model: str,
    temperature: float,
    settings: dict,
    tools: list[dict] | None = None,
):
    request = _build_chat_request(messages, model, temperature, settings, tools, stream=True)
    try:
        return _open_provider_request(request, settings)
    except urllib.error.HTTPError as exc:
        raise _http_error(settings, exc) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise ModelProviderError("无法连接模型服务，请稍后重试。") from exc


def _http_error(settings: dict, exc: urllib.error.HTTPError) -> ModelProviderError:
    messages = {
        400: "模型请求被拒绝，请检查模型 ID 和服务商是否匹配。",
        401: "模型 API Key 无效或已过期，请检查后重试。",
        403: "当前 API Key 没有该模型的调用权限。",
        404: "模型或接入点不存在，请检查模型 ID。",
        429: "模型服务限流或额度不足，请检查额度后重试。",
    }
    exc.close()
    return ModelProviderError(messages.get(exc.code, "模型服务暂时不可用，请稍后重试。"))


async def _iter_stream_events(response) -> AsyncIterator[dict]:
    """Yield parsed SSE `data:` payloads from a streaming provider response.

    Blank lines and comments are skipped by one synchronous read that returns a
    single data payload, so each ``asyncio.to_thread`` call yields at most one
    event. A stream is complete only after ``[DONE]`` or after a finish_reason
    followed by EOF; early EOF, upstream errors, malformed data and read failures
    are surfaced as fixed, safe ``ModelProviderError`` values.
    """
    stream_eof = object()

    def read_data_line():
        # One call consumes exactly one data line, no matter how many blank
        # lines or comments precede it.
        while True:
            raw = response.readline()
            if not raw:
                return stream_eof
            line = raw.decode("utf-8", errors="replace").strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                return line[len("data:"):].strip()

    saw_finish_reason = False
    while True:
        try:
            data = await asyncio.to_thread(read_data_line)
        except ModelProviderError:
            raise
        except Exception as exc:
            raise ModelProviderError("读取模型流式响应失败，请稍后重试。") from exc

        if data is stream_eof:
            if saw_finish_reason:
                return
            raise ModelProviderError("模型流式响应提前结束，请稍后重试。")

        if data == "[DONE]":
            return

        try:
            event = json.loads(data)
        except (TypeError, ValueError) as exc:
            raise ModelProviderError("模型服务返回了无法解析的流式响应。") from exc

        if not isinstance(event, dict):
            raise ModelProviderError("模型服务返回了无法解析的流式响应。")
        if event.get("error"):
            raise ModelProviderError("模型服务返回了错误响应，请稍后重试。")

        choices = event.get("choices")
        if choices is not None and not isinstance(choices, list):
            raise ModelProviderError("模型服务返回了无效的流式响应。")
        for choice in choices or []:
            if not isinstance(choice, dict):
                raise ModelProviderError("模型服务返回了无效的流式响应。")
            delta = choice.get("delta")
            if delta is not None and not isinstance(delta, dict):
                raise ModelProviderError("模型服务返回了无效的流式响应。")
            if choice.get("finish_reason"):
                saw_finish_reason = True

        yield event


def _merge_tool_call_deltas(pending: dict[int, dict], deltas: list) -> None:
    for position, delta in enumerate(deltas):
        if not isinstance(delta, dict):
            continue
        index = delta.get("index", position)
        call = pending.setdefault(
            index,
            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
        )
        if delta.get("id"):
            call["id"] = delta["id"]
        if delta.get("type"):
            call["type"] = delta["type"]
        function = delta.get("function") or {}
        if function.get("name"):
            call["function"]["name"] = function["name"]
        arguments = function.get("arguments")
        if isinstance(arguments, dict):
            call["function"]["arguments"] = json.dumps(arguments, ensure_ascii=False)
        elif arguments:
            call["function"]["arguments"] += arguments


def _tool_usage(tool_details: list) -> BotUsage | None:
    if not tool_details:
        return None
    return BotUsage(
        action_details=[
            ActionDetail(
                name="tool_calling",
                count=len(tool_details),
                tool_details=tool_details,
            )
        ]
    )


def _provider_settings() -> dict:
    connection = current_model_connection()
    if connection:
        return connection_settings(connection)
    if config.llm_provider == "zhipu":
        return {
            "label": "Zhipu",
            "api_key": config.zhipu_api_key,
            "api_key_name": "ZHIPU_API_KEY",
            "base_url": config.zhipu_base_url,
            "model": config.zhipu_model,
        }
    return {
        "label": "DeepSeek",
        "api_key": config.deepseek_api_key,
        "api_key_name": "DEEPSEEK_API_KEY",
        "base_url": config.deepseek_base_url,
        "model": config.deepseek_model,
    }


def _to_openai_message(message: ArkMessage | dict) -> dict:
    if isinstance(message, dict):
        return message
    content = message.content
    if isinstance(content, list):
        content = json.dumps(content, ensure_ascii=False)
    return {
        "role": message.role,
        "content": content or "",
    }


def _chat_completions_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _extract_content(payload: dict) -> str:
    choices = payload.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    return message.get("content") or ""


def _extract_tool_calls(payload: dict) -> list[dict]:
    choices = payload.get("choices") or []
    if not choices:
        return []
    message = (choices[0].get("message") or {})
    tool_calls = message.get("tool_calls") or []
    return tool_calls if isinstance(tool_calls, list) else []


def _assistant_tool_call_message(payload: dict) -> dict:
    choices = payload.get("choices") or []
    message = (choices[0].get("message") or {}) if choices else {}
    return {
        "role": "assistant",
        "content": message.get("content") or "",
        "tool_calls": message.get("tool_calls") or [],
    }


def _validate_response_metadata(payload: dict) -> None:
    for name, expected in (("id", str), ("model", str), ("created", int)):
        if payload.get(name) is not None and not isinstance(payload[name], expected):
            raise ModelProviderError("模型服务返回了无效的响应信息。")
    choices = payload.get("choices") or []
    if choices and not isinstance(choices[0].get("finish_reason"), (str, type(None))):
        raise ModelProviderError("模型服务返回了无效的结束状态。")


def _make_response(content: str, raw_payload: dict) -> ArkChatResponse:
    _validate_response_metadata(raw_payload)
    return ArkChatResponse(
        id=raw_payload.get("id") or f"{active_provider()}-{uuid4().hex}",
        created=raw_payload.get("created") or int(time.time()),
        model=raw_payload.get("model") or _provider_settings()["model"],
        object="chat.completion",
        choices=[
            Choice(
                index=0,
                finish_reason=_normalize_finish_reason(
                    (raw_payload.get("choices") or [{}])[0].get("finish_reason")
                ),
                message={"role": "assistant", "content": content},
            )
        ],
        metadata={"provider": active_provider()},
    )
