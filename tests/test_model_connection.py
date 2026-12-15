import http.client
import io
import json
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import backend.config as config
import backend.main as main
from backend.app.agents import support
import backend.next_question as next_question
import backend.quality_inspection as quality_inspection
import backend.summary as summary


def model_headers(provider="deepseek", key="page-model-secret", model="page-model"):
    return {
        "X-API-Key": "business-secret",
        "X-LLM-Provider": provider,
        "X-LLM-API-Key": key,
        "X-LLM-Model": model,
    }


def completion(model="page-model", content="Model connected"):
    return io.BytesIO(json.dumps({
        "id": "test-completion", "model": model, "created": 123,
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": content}}],
    }).encode())


@pytest.fixture
def model_client(monkeypatch):
    monkeypatch.setattr(config, "llm_provider", "deepseek")
    monkeypatch.setattr(config, "deepseek_api_key", "server-model-secret")
    monkeypatch.setattr(config, "deepseek_model", "server-model")
    monkeypatch.setattr(config, "deepseek_base_url", "https://server-model.invalid/v1")
    monkeypatch.setattr(config, "knowledge_provider", "mysql")
    monkeypatch.setattr("backend.app.core.auth.api_keys", ["business-secret"])
    monkeypatch.setattr("backend.app.core.auth.refund_approver_keys", [])
    for module in (support, summary, quality_inspection, next_question):
        monkeypatch.setattr(module, "mock_mode", False)
    with TestClient(main.create_server().app, raise_server_exceptions=False) as client:
        yield client


@pytest.mark.parametrize("provider,url", [
    ("deepseek", "https://api.deepseek.com/chat/completions"),
    ("zhipu", "https://open.bigmodel.cn/api/paas/v4/chat/completions"),
    ("volcengine", "https://ark.cn-beijing.volces.com/api/v3/chat/completions"),
])
def test_connection_probe_really_calls_selected_provider(model_client, provider, url):
    requests = []
    def upstream(request, timeout):
        requests.append(request)
        return completion()
    with patch("urllib.request.urlopen", side_effect=upstream):
        response = model_client.post("/api/llm/test", headers=model_headers(provider))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "connected"
    assert response.json()["provider"] == provider
    assert response.json()["model"] == "page-model"
    assert response.json()["latency_ms"] >= 0
    assert len(requests) == 1
    request = requests[0]
    assert request.full_url == url
    assert request.get_header("Authorization") == "Bearer page-model-secret"
    body = json.loads(request.data)
    assert body["model"] == "page-model"
    assert body["messages"]
    assert "tools" not in body
    assert "page-model-secret" not in response.text


@pytest.mark.parametrize("path,body,field", [
    ("/api/chat", {"account_id": "model-ui", "message": "hello", "support_functions": []}, "answer"),
    ("/api/summary", {"messages": [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}]}, "summary"),
    ("/api/quality-check", {"account_id": "model-ui", "content": "hello"}, "result"),
])
def test_saved_model_settings_are_used_for_real_features(model_client, path, body, field):
    def upstream(request, timeout):
        assert request.get_header("Authorization") == "Bearer page-model-secret"
        assert json.loads(request.data)["model"] == "page-model"
        return completion(content="Configured model reply")
    with patch("urllib.request.urlopen", side_effect=upstream):
        response = model_client.post(path, json=body, headers=model_headers("zhipu"))
    assert response.status_code == 200, response.text
    assert response.json()[field] == "Configured model reply"
    assert response.json()["metadata"]["provider"] == "zhipu"
    assert "page-model-secret" not in response.text
    if field == "answer":
        stored = model_client.get(
            "/api/conversations/" + response.json()["conversation_id"],
            params={"account_id": "model-ui"}, headers={"X-API-Key": "business-secret"},
        )
        assert stored.status_code == 200
        assert "page-model-secret" not in stored.text


def test_page_credentials_override_demo_mode(model_client, monkeypatch):
    monkeypatch.setattr("backend.app.agents.support.mock_mode", True)
    with patch("urllib.request.urlopen", return_value=completion(content="Real provider reply")):
        response = model_client.post("/api/chat", json={"message": "hello"}, headers=model_headers())
    assert response.status_code == 200
    assert response.json()["answer"] == "Real provider reply"


@pytest.mark.parametrize("streaming", [False, True])
def test_legacy_chat_keeps_page_credentials_during_response(model_client, streaming):
    requests = []
    def upstream(request, timeout):
        requests.append(request)
        if streaming:
            event = {"id": "stream-page", "model": "page-model", "choices": [
                {"index": 0, "delta": {"role": "assistant", "content": "Legacy model reply"}, "finish_reason": "stop"}
            ]}
            return io.BytesIO(("data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n").encode())
        return completion(content="Legacy model reply")
    with patch("urllib.request.urlopen", side_effect=upstream):
        response = model_client.post("/api/v3/bots/chat/completions", headers=model_headers("volcengine"), json={
            "model": "customer-service-agent", "stream": streaming,
            "messages": [{"role": "user", "content": "hello"}],
            "metadata": {"account_id": "model-legacy", "support_functions": []},
        })
    assert response.status_code == 200, response.text
    assert "Legacy model reply" in response.text
    assert "page-model-secret" not in response.text
    assert len(requests) == 1
    assert requests[0].get_header("Authorization") == "Bearer page-model-secret"
    assert json.loads(requests[0].data)["stream"] is streaming


def test_model_key_cannot_replace_backend_access_key(model_client):
    headers = model_headers()
    headers.pop("X-API-Key")
    with patch("urllib.request.urlopen") as upstream:
        response = model_client.post("/api/llm/test", headers=headers)
    assert response.status_code == 401
    upstream.assert_not_called()


def test_provider_catalog_does_not_disclose_server_keys(model_client):
    response = model_client.get("/api/llm/providers", headers={"X-API-Key": "business-secret"})
    assert response.status_code == 200
    assert {item["id"] for item in response.json()["providers"]} == {"deepseek", "zhipu", "volcengine", "custom"}
    assert "server-model-secret" not in response.text
    assert "business-secret" not in response.text


@pytest.mark.parametrize("override", [
    {"X-LLM-Provider": "https://attacker.invalid"},
    {"X-LLM-API-Key": ""}, {"X-LLM-API-Key": "bad\nsecret"},
    {"X-LLM-Model": ""}, {"X-LLM-Model": "x" * 201},
])
def test_invalid_page_settings_fail_before_network(model_client, override):
    with patch("urllib.request.urlopen") as upstream:
        response = model_client.post("/api/llm/test", headers={**model_headers(), **override})
    assert response.status_code == 422
    assert "page-model-secret" not in response.text
    upstream.assert_not_called()


def test_probe_requires_page_credentials_instead_of_testing_server_default(model_client):
    with patch("urllib.request.urlopen") as upstream:
        response = model_client.post("/api/llm/test", headers={"X-API-Key": "business-secret"})
    assert response.status_code == 422
    upstream.assert_not_called()


def test_request_credentials_are_isolated_and_default_is_restored(model_client):
    barrier = threading.Barrier(2)
    seen = []
    def upstream(request, timeout):
        model = json.loads(request.data)["model"]
        key = request.get_header("Authorization")
        seen.append((model, key))
        if model != "server-model":
            barrier.wait(timeout=5)
        return completion(model=model, content=model)
    with patch("urllib.request.urlopen", side_effect=upstream):
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(model_client.post, "/api/llm/test", headers=model_headers(provider, key, model))
                       for provider, key, model in [("deepseek", "key-A", "model-A"), ("zhipu", "key-B", "model-B")]]
            results = [future.result() for future in futures]
        fallback = model_client.post("/api/chat", json={"message": "hello"}, headers={"X-API-Key": "business-secret"})
    assert [response.status_code for response in results] == [200, 200]
    assert [response.json()["provider"] for response in results] == ["deepseek", "zhipu"]
    assert fallback.status_code == 200
    assert fallback.json()["answer"] == "server-model"
    assert sorted(seen) == [("model-A", "Bearer key-A"), ("model-B", "Bearer key-B"), ("server-model", "Bearer server-model-secret")]
    assert config.deepseek_api_key == "server-model-secret"


@pytest.mark.parametrize("failure", ["unauthorized", "rate_limit", "network", "truncated", "invalid_utf8", "invalid_json", "wrong_shape", "empty_reply"])
def test_failed_probe_never_reports_success_or_leaks_provider_details(model_client, failure):
    private = "private upstream detail page-model-secret"
    def upstream(request, timeout):
        if failure in ("unauthorized", "rate_limit"):
            raise urllib.error.HTTPError(request.full_url, 401 if failure == "unauthorized" else 429, private, {}, io.BytesIO(private.encode()))
        if failure == "network":
            raise urllib.error.URLError(private)
        if failure == "truncated":
            raise http.client.IncompleteRead(private.encode(), 100)
        if failure == "invalid_utf8":
            return io.BytesIO(b"\xff")
        if failure == "invalid_json":
            return io.BytesIO(private.encode())
        if failure == "wrong_shape":
            return io.BytesIO(b'{"status":"ok"}')
        return completion(content="")
    with patch("urllib.request.urlopen", side_effect=upstream), patch("backend.llm_provider.log_event") as logs:
        response = model_client.post("/api/llm/test", headers=model_headers())
    assert response.status_code == 502, response.text
    assert "detail" in response.json()
    assert "connected" not in response.text
    assert "page-model-secret" not in response.text + str(logs.call_args_list)
    assert "private upstream detail" not in response.text + str(logs.call_args_list)


@pytest.mark.parametrize("path", ["/api/llm/test", "/api/v3/bots/chat/completions/summary"])
@pytest.mark.parametrize("bad_field", ["created", "model", "content", "tool_calls"])
def test_malformed_completion_fields_are_sanitized_before_sdk_handling(model_client, caplog, path, bad_field):
    private = "private-upstream-payment-detail"
    payload = {"id": "result", "model": "page-model", "created": 123,
               "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}]}
    if bad_field == "created":
        payload[bad_field] = private
    elif bad_field == "model":
        payload[bad_field] = {"private": private}
    elif bad_field == "content":
        payload["choices"][0]["message"][bad_field] = {"private": private}
    else:
        payload["choices"][0]["message"][bad_field] = [private]
    with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(payload).encode())):
        response = model_client.post(path, headers=model_headers(), json={
            "model": "customer-service-agent", "stream": False,
            "messages": [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}],
        })
    assert response.status_code == 502
    assert "ModelProviderError" in response.text or "模型服务" in response.text
    assert private not in response.text + caplog.text


CUSTOM_URL = "https://provider.example.com/openai/v1"


def custom_headers(**overrides):
    return {**model_headers("custom"), "X-LLM-Base-URL": CUSTOM_URL, **overrides}


@pytest.fixture
def local_manual_urls(monkeypatch):
    monkeypatch.setattr(config, "custom_llm_base_urls", "")
    monkeypatch.setattr(config, "custom_llm_manual_urls", True)
    monkeypatch.setenv("_FAAS_RUNTIME_HOST", "127.0.0.1")
    monkeypatch.setenv("APP_ENV", "development")


def test_manual_address_requires_access_and_uses_public_transport(model_client, local_manual_urls):
    from backend.llm_provider import _PublicHTTPSHandler

    assert model_client.get("/api/llm/providers").status_code == 401
    data = model_client.get("/api/llm/providers", headers={"X-API-Key": "business-secret"}).json()
    assert next(p for p in data["providers"] if p["id"] == "custom")["allow_manual_url"]
    with patch("urllib.request.build_opener") as opener:
        opener.return_value.open.return_value = completion()
        response = model_client.post("/api/llm/test", headers=custom_headers(
            **{"X-LLM-Base-URL": CUSTOM_URL + "/chat/completions/"},
        ))
    assert response.status_code == 200
    assert isinstance(opener.call_args.args[-1], _PublicHTTPSHandler)
    assert opener.return_value.open.call_args.args[0].full_url == CUSTOM_URL + "/chat/completions"


@pytest.mark.parametrize("profile,host,urls", [
    ("production", "127.0.0.1", ""),
    ("development", "0.0.0.0", ""),
    ("development", "127.0.0.1", "https://approved.example.com/v1"),
    ("development", "127.0.0.1", "invalid"),
])
def test_manual_urls_cannot_override_server_policy(model_client, local_manual_urls, monkeypatch, profile, host, urls):
    monkeypatch.setenv("APP_ENV", profile)
    monkeypatch.setenv("_FAAS_RUNTIME_HOST", host)
    monkeypatch.setattr(config, "custom_llm_base_urls", urls)
    with patch("urllib.request.build_opener") as opener:
        assert model_client.post("/api/llm/test", headers=custom_headers()).status_code == 422
        opener.assert_not_called()


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "::1", "fc00::1", "::ffff:127.0.0.1"])
def test_manual_url_rejects_mixed_private_dns_results(model_client, local_manual_urls, ip):
    results = [(0, 0, 0, "", (addr, 443)) for addr in ("8.8.8.8", ip)]
    with patch("socket.getaddrinfo", return_value=results), patch("socket.create_connection") as connect:
        response = model_client.post("/api/llm/test", headers=custom_headers())
    assert response.status_code == 502
    assert "公网地址" in response.text
    connect.assert_not_called()


def test_manual_url_connects_to_checked_ip_with_original_tls_hostname():
    from backend.llm_provider import _PublicHTTPSConnection

    conn = _PublicHTTPSConnection("provider.example.com", timeout=60)
    with patch("socket.getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]), \
            patch("socket.create_connection") as connect, patch.object(conn._context, "wrap_socket") as wrap:
        conn.connect()
    connect.assert_called_once_with(("8.8.8.8", 443), 60, None)
    assert wrap.call_args.kwargs["server_hostname"] == "provider.example.com"


@pytest.mark.parametrize("path,body,field", [
    ("/api/llm/test", None, "status"),
    ("/api/chat", {"account_id": "model-ui", "message": "hello", "support_functions": []}, "answer"),
    ("/api/summary", {"messages": [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}]}, "summary"),
    ("/api/quality-check", {"account_id": "model-ui", "content": "hello"}, "result"),
])
def test_allowed_custom_provider_handles_probe_chat_summary_and_quality(
    model_client, monkeypatch, path, body, field,
):
    monkeypatch.setattr(config, "custom_llm_base_urls", CUSTOM_URL + "/chat/completions/")
    with patch("urllib.request.build_opener") as opener:
        opener.return_value.open.return_value = completion(content="Custom reply")
        response = model_client.post(path, headers=custom_headers(), json=body)
    assert response.status_code == 200, response.text
    assert response.json()[field] == ("connected" if field == "status" else "Custom reply")
    request = opener.return_value.open.call_args.args[0]
    assert request.full_url == CUSTOM_URL + "/chat/completions"
    assert request.get_header("Authorization") == "Bearer page-model-secret"
    assert json.loads(request.data)["model"] == "page-model"
    assert "page-model-secret" not in response.text
    assert config.llm_provider == "deepseek"


def test_custom_provider_uses_the_same_guard_for_streams(model_client, monkeypatch):
    monkeypatch.setattr(config, "custom_llm_base_urls", CUSTOM_URL)
    event = {"id": "custom-stream", "model": "page-model", "choices": [
        {"index": 0, "delta": {"role": "assistant", "content": "custom stream reply"}, "finish_reason": "stop"}
    ]}
    data = f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n".encode()
    with patch("urllib.request.build_opener") as opener:
        opener.return_value.open.return_value = io.BytesIO(data)
        response = model_client.post("/api/v3/bots/chat/completions", headers=custom_headers(), json={
            "model": "page-model", "stream": True, "messages": [{"role": "user", "content": "hi"}],
        })
    assert response.status_code == 200
    assert "custom stream reply" in response.text
    assert opener.return_value.open.call_args.args[0].full_url == CUSTOM_URL + "/chat/completions"
    assert json.loads(opener.return_value.open.call_args.args[0].data)["stream"] is True


@pytest.mark.parametrize("provider,url", [
    ("custom", ""), ("custom", "https://another.example.com/v1"),
    ("custom", "https://provider.example.com/another/v1"),
    ("custom", "http://provider.example.com/openai/v1"),
    ("deepseek", CUSTOM_URL),
])
def test_custom_destination_requires_an_exact_admin_allowlist_match(model_client, monkeypatch, provider, url):
    monkeypatch.setattr(config, "custom_llm_base_urls", CUSTOM_URL)
    with patch("urllib.request.build_opener") as custom, patch("urllib.request.urlopen") as official:
        response = model_client.post("/api/llm/test", headers=custom_headers(
            **{"X-LLM-Provider": provider, "X-LLM-Base-URL": url},
        ))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "InvalidModelConfig"
    custom.assert_not_called()
    official.assert_not_called()
    assert "page-model-secret" not in response.text


def test_catalog_exposes_only_valid_deduplicated_addresses(model_client, monkeypatch):
    monkeypatch.setattr(config, "custom_llm_base_urls", ",".join([
        CUSTOM_URL + "/", "https://PROVIDER.example.com:443/openai/v1/chat/completions",
        "http://provider.example.com/v1", "https://localhost/v1", "https://127.0.0.1/v1",
        "https://provider.example.com/v1?secret=value",
    ]))
    data = model_client.get("/api/llm/providers", headers={"X-API-Key": "business-secret"}).json()
    assert data["default_provider"] == "deepseek"
    custom = next(p for p in data["providers"] if p["id"] == "custom")
    assert custom["base_urls"] == [CUSTOM_URL]
    assert "secret=value" not in json.dumps(data)


def test_custom_transport_disables_proxy_and_refuses_redirect(model_client, monkeypatch):
    from backend.llm_provider import _NoProviderRedirect

    monkeypatch.setattr(config, "custom_llm_base_urls", CUSTOM_URL)
    with patch("urllib.request.build_opener") as opener:
        opener.return_value.open.side_effect = urllib.error.HTTPError(CUSTOM_URL, 302, "", {}, io.BytesIO())
        response = model_client.post("/api/llm/test", headers=custom_headers())
    assert response.status_code == 502
    assert "page-model-secret" not in response.text
    proxy, redirects = opener.call_args.args
    assert isinstance(proxy, urllib.request.ProxyHandler) and not proxy.proxies
    assert isinstance(redirects, _NoProviderRedirect)
    assert redirects.redirect_request(None, None, 302, "", {}, "https://another.example.com") is None
