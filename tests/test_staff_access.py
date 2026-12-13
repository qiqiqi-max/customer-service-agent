import asyncio
import json
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

import backend.main as main
from backend.data.refunds import create_refund_request
from tests.fixtures import seed_demo_account


@pytest.fixture
def staff_client(monkeypatch):
    config = json.dumps([
        {"id": "agent-1", "api_key": "agent-key", "accounts": ["staff-customer"]},
        {"id": "reviewer-1", "api_key": "reviewer-key", "accounts": ["staff-customer"],
         "can_approve_refunds": True, "can_review_faq": True},
    ])
    monkeypatch.setenv("STAFF_ACCESS_JSON", config)
    monkeypatch.setattr("backend.app.core.auth.api_keys", ["old-business-key"])
    monkeypatch.setattr("backend.app.core.auth.refund_approver_keys", ["old-approver-key"])
    monkeypatch.setattr("backend.app.agents.support.mock_mode", True)
    with TestClient(main.create_server().app) as client:
        yield client


@pytest.mark.parametrize(("method", "path", "body"), [
    ("GET", "/api/conversations?account_id=other-customer", None),
    ("GET", "/api/conversations/hidden?account_id=other-customer", None),
    ("GET", "/api/conversations/hidden/tool-calls?account_id=other-customer", None),
    ("GET", "/api/quality-reviews?account_id=other-customer", None),
    ("GET", "/api/faq-candidates?account_id=other-customer", None),
    ("GET", "/api/refunds/hidden?account_id=other-customer", None),
    ("POST", "/api/chat", {"message": "查订单", "account_id": "other-customer"}),
    ("POST", "/api/quality-check", {"content": "检查", "account_id": "other-customer"}),
    ("POST", "/api/faqs", {"question": "q", "answer": "a", "score": 5, "account_id": "other-customer"}),
    ("POST", "/api/v3/bots/chat/completions/save_faq",
     {"question": "q", "answer": "a", "score": 5, "account_id": "other-customer"}),
    ("POST", "/api/v3/bots/chat/completions", {
        "model": "customer-service-agent", "stream": True,
        "messages": [{"role": "user", "content": "查订单"}],
        "metadata": {"account_id": "other-customer"},
    }),
])
def test_staff_cannot_access_other_customers(staff_client, method, path, body):
    response = staff_client.request(method, path, json=body, headers={"X-API-Key": "agent-key"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "AccountAccessDenied"


def test_staff_key_allows_assigned_customer_and_disables_shared_credentials(staff_client):
    path = "/api/conversations?account_id=staff-customer"
    assert staff_client.get(path, headers={"Authorization": "Bearer agent-key"}).status_code == 200
    for key in ("old-business-key", "old-approver-key", ""):
        assert staff_client.get(path, headers={"X-API-Key": key}).status_code == 401
    response = staff_client.post("/api/chat", headers={"X-API-Key": "agent-key"}, json={
        "message": "你好", "account_id": "staff-customer",
    })
    assert response.status_code == 200
    response = staff_client.post("/api/v3/bots/chat/completions", headers={"X-API-Key": "agent-key"}, json={
        "model": "customer-service-agent", "stream": True,
        "messages": [{"role": "user", "content": "你好"}],
        "metadata": {"account_id": "staff-customer"},
    })
    assert response.status_code == 200
    assert "data:" in response.text


def test_refund_actions_check_scope_and_record_staff_identity(staff_client):
    from backend.data.orders import get_all_orders

    account = "staff-customer"
    seed_demo_account(account)
    orders = asyncio.run(get_all_orders(account))
    order = next(row for row in orders if row.get("tracking_number"))
    refund = asyncio.run(create_refund_request(account, order["order_id"]))
    path = f"/api/refunds/{refund['id']}/approve"
    reviewer = {"X-API-Key": "reviewer-key"}
    assert staff_client.post(path, headers=reviewer, json={"account_id": "other-customer"}).status_code == 403
    assert staff_client.post(path, headers={"X-API-Key": "agent-key"}, json={"account_id": account}).status_code == 403
    response = staff_client.post(path, headers=reviewer, json={"account_id": account})
    assert response.status_code == 200
    assert response.json()["approved_by"] == "reviewer-1"


def test_staff_credentials_are_not_forwarded_to_models(staff_client, monkeypatch):
    from arkitect.utils.context import get_headers

    provider_headers = []

    async def model_response(_request):
        provider_headers.append(dict(get_headers()))
        return main._text_response(None, "mock-model", "ok", None, "mock-conversation")

    monkeypatch.setattr("backend.app.api.chat._run_non_stream_chat", model_response)
    body = {"message": "hello", "account_id": "staff-customer"}
    assert staff_client.post("/api/chat", headers={"Authorization": "Bearer agent-key"}, json=body).status_code == 200
    assert staff_client.post("/api/chat", headers={
        "X-API-Key": "agent-key", "Authorization": "Bearer separate-model-key",
    }, json=body).status_code == 200
    assert "authorization" not in provider_headers[0]
    assert "x-api-key" not in provider_headers[1]
    assert provider_headers[1]["authorization"] == "Bearer separate-model-key"


def test_invalid_staff_configuration_fails_startup_without_disclosing_secrets():
    env = {**os.environ, "STAFF_ACCESS_JSON": '[{"id":"agent","api_key":"SENSITIVE_TEST"}]'}
    result = subprocess.run([sys.executable, "-c", "from backend import main; main.create_server()"],
                            env=env, text=True, capture_output=True, timeout=30)
    assert result.returncode != 0
    assert "STAFF_ACCESS_JSON" in result.stderr
    assert "SENSITIVE_TEST" not in result.stderr
