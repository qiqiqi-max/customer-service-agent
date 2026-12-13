import http.client
import io
import json
import threading
import urllib.error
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
    assert {item["id"] for item in response.json()["providers"]} == {"deepseek", "zhipu", "volcengine"}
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
