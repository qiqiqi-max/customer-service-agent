import asyncio
import io
import json
import time
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update

import backend.config as config
from backend import main, staff_login
from backend.database import shared_model, staff_passwords, staff_sessions, write_transaction
from backend.staff_access import key_digest

ADMIN = "login-admin"
AGENT = "login-agent"
PASSWORD = "test-password-for-login"
NEW = "test-replacement-password"
MODEL = {"X-LLM-Provider": "deepseek", "X-LLM-Model": "team-model", "X-LLM-API-Key": "server-only-secret"}


@pytest.fixture
def client(monkeypatch):
    users = [{"id": user, "api_key": "old-" + user, "accounts": ["100000"], "can_manage": user == ADMIN}
             for user in (ADMIN, AGENT)]
    monkeypatch.setenv("STAFF_ACCESS_JSON", json.dumps(users))
    monkeypatch.setenv("MODEL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(config, "knowledge_provider", "mysql")
    monkeypatch.setattr(staff_login, "ITERATIONS", 1000)
    with write_transaction() as conn:
        for user in users:
            staff_login.set_password(conn, user["id"], key_digest(user["api_key"]).hex(),
                                     staff_login.password_hash(PASSWORD), temporary=False)
    with TestClient(main.create_server().app) as test_client:
        yield test_client
    with write_transaction() as conn:
        conn.execute(delete(shared_model))
        conn.execute(delete(staff_passwords).where(staff_passwords.c.staff_id.in_([ADMIN, AGENT, "login-managed"])))


def login(client, username, password=PASSWORD):
    result = client.post("/api/auth/login", json={"username": username, "password": password})
    assert result.status_code == 200, result.text
    assert password not in result.text
    assert result.headers["cache-control"] == "no-store"
    return {"X-Staff-Session": result.json()["token"]}


def test_logout_during_ticket_assistance_discards_result(client, monkeypatch):
    from backend.app.repositories import tickets

    headers = login(client, AGENT)
    ticket_id, message_id = tickets.create_ticket("100000", "查询包裹", None)
    url = f"/api/support/tickets/{ticket_id}"
    assert client.post(url + "/claim", headers=headers).status_code == 200

    async def generate(ticket, tone, draft):
        await asyncio.to_thread(staff_login.logout, headers["X-Staff-Session"])
        return {"summary": "旧会话的结果"}

    monkeypatch.setattr("backend.app.services.ticket_assistant.generate", generate)
    result = client.post(url + "/assist", headers=headers, json={"message_id": message_id})
    assert result.status_code == 401 and "旧会话的结果" not in result.text


def test_password_and_session_lifecycle(client):
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/admin/staff", headers={"X-API-Key": "old-" + ADMIN}).status_code == 401
    assert client.post("/api/auth/login", json={"username": ADMIN, "password": "wrong"}).status_code == 401
    first = login(client, ADMIN)
    second = login(client, ADMIN)
    assert client.get("/api/auth/me", headers=first).json()["can_manage"]
    assert client.get("/api/admin/staff", headers=first).status_code == 200
    changed = client.post("/api/auth/password", headers=first, json={"current_password": PASSWORD, "new_password": NEW})
    assert changed.status_code == 200
    for headers in (first, second):
        assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert client.post("/api/auth/login", json={"username": ADMIN, "password": PASSWORD}).status_code == 401
    current = login(client, ADMIN, NEW)
    assert client.post("/api/auth/logout", headers=current).status_code == 200
    assert client.get("/api/auth/me", headers=current).status_code == 401
    with write_transaction() as conn:
        assert NEW not in conn.scalar(select(staff_passwords.c.password_hash).where(staff_passwords.c.staff_id == ADMIN))
        conn.execute(update(staff_sessions).values(expires_at=int(time.time()) - 1))
    assert client.get("/api/auth/me", headers={"X-Staff-Session": changed.json()["token"]}).status_code == 401


def test_throttle_and_scope(client):
    user = login(client, AGENT)
    assert client.get("/api/admin/staff", headers=user).status_code == 403
    assert client.get("/api/conversations?account_id=other", headers=user).status_code == 403
    assert client.get("/api/conversations?account_id=100000", headers=user).status_code == 200
    for _ in range(5):
        assert client.post("/api/auth/login", json={"username": AGENT, "password": "bad"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": AGENT, "password": PASSWORD}).status_code == 401


def test_managed_password_reset_roles_and_disabling(client):
    admin = login(client, ADMIN)
    path = "/api/admin/staff/login-managed"
    created = client.post("/api/admin/staff", headers=admin, json={
        "id": "login-managed", "role": "agent", "accounts": ["100000"],
    }).json()
    assert "api_key" not in created
    temporary = created["temporary_password"]
    user = login(client, "login-managed", temporary)
    assert client.get("/api/auth/me", headers=user).json()["must_change"]
    assert client.get("/api/support/tickets", headers=user).status_code == 403
    result = client.post("/api/auth/password", headers=user, json={"current_password": temporary, "new_password": NEW})
    user = {"X-Staff-Session": result.json()["token"]}
    assert client.get("/api/support/tickets", headers=user).status_code == 200
    assert not client.get("/api/auth/me", headers=user).json()["can_approve_refunds"]
    assert client.patch(path, headers=admin, json={"role": "supervisor", "accounts": ["updated"]}).status_code == 200
    assert client.get("/api/auth/me", headers=user).json()["can_approve_refunds"]
    assert client.get("/api/conversations?account_id=100000", headers=user).status_code == 403
    reset = client.post(path + "/reset-password", headers=admin).json()
    assert client.get("/api/auth/me", headers=user).status_code == 401
    new = login(client, "login-managed", reset["temporary_password"])
    for enabled in (False, True):
        assert client.patch(path, headers=admin, json={"enabled": enabled}).status_code == 200
        assert client.get("/api/auth/me", headers=new).status_code == 401


def test_admin_shared_model_and_background_replies(client):
    admin = login(client, ADMIN)
    user = login(client, AGENT)
    path = "/api/llm/config"
    assert client.get("/api/llm/providers", headers=user).status_code == 403
    assert client.put(path, headers={**user, **MODEL}).status_code == 403
    assert client.post("/api/llm/test", headers=user).status_code == 403
    assert client.delete(path, headers=user).status_code == 403
    body = {"account_id": "100000", "message": "test", "support_functions": []}
    assert client.post("/api/chat", headers={**user, **MODEL}, json=body).status_code == 403
    saved = client.put(path, headers={**admin, **MODEL})
    assert saved.status_code == 200, saved.text
    assert "server-only-secret" not in saved.text
    with write_transaction() as conn:
        assert "server-only-secret" not in conn.scalar(select(shared_model.c.encrypted_config))
    catalog = client.get("/api/llm/providers", headers=admin)
    assert catalog.json()["active"]["model"] == "team-model" and "server-only-secret" not in catalog.text

    def provider(request, timeout):
        assert request.get_header("Authorization") == "Bearer server-only-secret"
        assert json.loads(request.data)["model"] == "team-model"
        assert not request.has_header("X-staff-session")
        return io.BytesIO(json.dumps({"id": "reply", "model": "team-model", "created": 123, "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "Shared reply"}}
        ]}).encode())

    with patch("urllib.request.urlopen", side_effect=provider) as calls:
        assert client.post("/api/llm/test", headers=admin).status_code == 200
        result = client.post("/api/chat", headers=user, json=body)
        assert result.json()["answer"] == "Shared reply"
        assert "server-only-secret" not in result.text
        reply = asyncio.run(main.generate_ticket_reply("100000", "test-ticket-login", [{"role": "user", "content": "hello"}], None))
        assert reply.choices[0].message.content == "Shared reply"
        assert calls.call_count == 3
    assert client.delete(path, headers=admin).status_code == 200
    assert client.get("/api/llm/providers", headers=admin).json()["active"] is None
