import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

import backend.main as main


CUSTOMER = {"X-Customer-Key": "test-customer-a-key"}
OTHER_CUSTOMER = {"X-Customer-Key": "test-customer-b-key"}
AGENT = {"X-API-Key": "test-agent-key"}
TEAMMATE = {"X-API-Key": "test-teammate-key"}
OUTSIDER = {"X-API-Key": "test-outside-key"}
ACCOUNT = "support-customer-a"
OTHER_ACCOUNT = "support-customer-b"


def configure_ticket_access(monkeypatch):
    monkeypatch.setenv("CUSTOMER_ACCESS_JSON", json.dumps([
        {"account_id": ACCOUNT, "api_key": CUSTOMER["X-Customer-Key"]},
        {"account_id": OTHER_ACCOUNT, "api_key": OTHER_CUSTOMER["X-Customer-Key"]},
    ]))
    monkeypatch.setenv("STAFF_ACCESS_JSON", json.dumps([
        {"id": "support-agent", "api_key": AGENT["X-API-Key"], "accounts": [ACCOUNT]},
        {"id": "support-teammate", "api_key": TEAMMATE["X-API-Key"], "accounts": [ACCOUNT]},
        {"id": "support-outsider", "api_key": OUTSIDER["X-API-Key"], "accounts": [OTHER_ACCOUNT]},
    ]))
    monkeypatch.setattr("backend.app.agents.support.mock_mode", True)


@pytest.fixture
def portal(monkeypatch):
    configure_ticket_access(monkeypatch)
    with TestClient(main.create_server().app) as client:
        yield client


def create_ticket(client, message="请问售后怎么处理？"):
    response = client.post("/api/customer/tickets", headers=CUSTOMER, json={"message": message})
    assert response.status_code == 201, response.text
    return response.json()


def wait_for_ticket(client, ticket_id, predicate):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        response = client.get(f"/api/customer/tickets/{ticket_id}", headers=CUSTOMER)
        assert response.status_code == 200
        ticket = response.json()
        if predicate(ticket):
            return ticket
        sleep(0.03)
    pytest.fail("The ticket did not reach the expected state.")


def test_ticket_assist_guards_and_local_fallback(portal, monkeypatch):
    monkeypatch.setattr("backend.app.services.ticket_assistant.config.mock_mode", True)
    monkeypatch.setattr("backend.app.services.ticket_assistant.current_model_connection", lambda: None)
    tid = create_ticket(portal, "物流一直没更新，请帮忙核实快递单号")["id"]
    url = f"/api/support/tickets/{tid}/assist"
    assert portal.post(url, json={"message_id": 1, "tone": "standard"}, headers=AGENT).status_code == 409
    assert portal.post(url, json={"message_id": 1, "tone": "standard"}, headers=OUTSIDER).status_code == 404
    assert portal.post(url, json={"message_id": 1, "tone": "standard"}, headers=CUSTOMER).status_code == 401
    claimed = portal.post(f"/api/support/tickets/{tid}/claim", headers=AGENT).json()
    mid = claimed["messages"][-1]["id"]
    assert portal.post(url, json={"message_id": mid, "tone": "standard"}, headers=TEAMMATE).status_code == 409
    assert portal.post(url, json={"message_id": mid + 1, "tone": "standard"}, headers=AGENT).status_code == 409
    assert portal.post(url, json={"message_id": mid, "tone": "standard", "extra": 1}, headers=AGENT).status_code == 422
    before = portal.get(f"/api/support/tickets/{tid}", headers=AGENT).json()
    res = portal.post(url, json={"message_id": mid, "tone": "warm", "draft": "正在核实物流"}, headers=AGENT)
    assert res.status_code == 200
    body = res.json()
    assert body["message_id"] == mid and body["source"] == "local"
    assert body["intent"] == "物流查询"
    assert body["summary"] and body["intent"] and body["sentiment"] and body["reply"]
    assert isinstance(body["steps"], list) and isinstance(body["cautions"], list)
    assert portal.get(f"/api/support/tickets/{tid}", headers=AGENT).json() == before
    assert portal.post(f"/api/support/tickets/{tid}/close", headers=AGENT).status_code == 200
    assert portal.post(url, json={"message_id": mid, "tone": "brief"}, headers=AGENT).status_code == 409


def test_ticket_assist_conflict_when_closed_during_generation(portal, monkeypatch):
    from backend.app.repositories import tickets as ticket_repo

    tid = create_ticket(portal, "包裹签收异常，请尽快处理")["id"]
    mid = portal.post(f"/api/support/tickets/{tid}/claim", headers=AGENT).json()["messages"][-1]["id"]

    async def fake_generate(ticket, tone, draft):
        await asyncio.to_thread(ticket_repo.close_ticket, ticket["id"], frozenset({ACCOUNT}), "support-agent")
        return {}

    monkeypatch.setattr("backend.app.services.ticket_assistant.generate", fake_generate)
    res = portal.post(
        f"/api/support/tickets/{tid}/assist",
        json={"message_id": mid, "tone": "standard"},
        headers=AGENT,
    )
    assert res.status_code == 409


def test_customer_and_agent_complete_ticket_lifecycle(portal):
    ticket = create_ticket(portal)
    ticket = wait_for_ticket(portal, ticket["id"], lambda current: len(current["messages"]) == 2)
    assert ticket["status"] == "open"
    assert [message["source"] for message in ticket["messages"]] == ["customer", "agent"]
    assert "metadata" not in ticket["messages"][1]
    ticket_id = ticket["id"]
    customer_url = f"/api/customer/tickets/{ticket_id}"
    staff_url = f"/api/support/tickets/{ticket_id}"

    waiting = portal.post(f"{customer_url}/handoff", headers=CUSTOMER)
    assert waiting.json()["status"] == "waiting"
    queue = portal.get("/api/support/tickets", headers=AGENT).json()["tickets"]
    assert any(row["id"] == ticket_id and row["status"] == "waiting" for row in queue)
    assert portal.post(f"{staff_url}/messages", headers=AGENT, json={"message": "还没认领"}).status_code == 409

    claimed = portal.post(f"{staff_url}/claim", headers=AGENT)
    assert claimed.json()["assignee_id"] == "support-agent"
    assert portal.post(f"{staff_url}/claim", headers=TEAMMATE).status_code == 409
    assert portal.post(f"{staff_url}/claim", headers=AGENT).status_code == 200

    assert portal.post(f"{staff_url}/messages", headers=TEAMMATE, json={"message": "越权回复"}).status_code == 409
    sent = portal.post(f"{customer_url}/messages", headers=CUSTOMER, json={"message": "补充说明"})
    assert sent.status_code == 200
    assert sent.json()["messages"][-1]["source"] == "customer"
    reply = portal.post(f"{staff_url}/messages", headers=AGENT, json={"message": "人工答复"})
    assert reply.json()["messages"][-1]["source"] == "staff"
    assert reply.json()["messages"][-1]["author_id"] == "support-agent"

    closed = portal.post(f"{staff_url}/close", headers=AGENT)
    assert closed.json()["closed_by"] == "support-agent"
    assert portal.post(f"{staff_url}/close", headers=AGENT).status_code == 200
    current = portal.get(customer_url, headers=CUSTOMER).json()
    assert current["status"] == "closed"
    assert current["messages"][-1]["content"] == "人工答复"
    assert "author_id" not in current["messages"][-1]
    assert portal.post(f"{customer_url}/messages", headers=CUSTOMER, json={"message": "结单后"}).status_code == 409
    assert portal.post(f"{staff_url}/messages", headers=AGENT, json={"message": "结单后"}).status_code == 409
    assert all(row["id"] != ticket_id for row in portal.get("/api/support/tickets", headers=AGENT).json()["tickets"])
    history = portal.get("/api/support/tickets?status=closed", headers=AGENT).json()["tickets"]
    assert any(row["id"] == ticket_id for row in history)


def test_customer_and_staff_scope_and_legacy_entrypoints(portal):
    assert portal.post("/api/customer/tickets", json={"message": "未认证"}).status_code == 401
    assert portal.get("/api/support/tickets", headers=CUSTOMER).status_code == 401
    ticket = create_ticket(portal)
    ticket_id = ticket["id"]
    assert portal.get(f"/api/customer/tickets/{ticket_id}", headers=OTHER_CUSTOMER).status_code == 404
    assert portal.get(f"/api/support/tickets/{ticket_id}", headers=OUTSIDER).status_code == 404
    assert portal.get("/api/support/tickets", headers=OUTSIDER).json()["tickets"] == []
    assert portal.get(f"/api/conversations/{ticket_id}", headers=AGENT, params={"account_id": ACCOUNT}).status_code == 404
    response = portal.post("/api/chat", headers=AGENT, json={
        "account_id": ACCOUNT, "conversation_id": ticket_id, "message": "绕过工单追加",
    })
    assert response.status_code == 409
    response = portal.post("/api/v3/bots/chat/completions", headers=AGENT, json={
        "model": "test", "stream": True, "messages": [{"role": "user", "content": "绕过工单追加"}],
        "metadata": {"account_id": ACCOUNT, "conversation_id": ticket_id},
    })
    assert response.status_code == 409


def test_customer_can_link_only_their_own_order(portal, monkeypatch):
    from backend.data.orders import get_all_orders
    from tests.fixtures import seed_demo_account

    account_orders = asyncio.run(get_all_orders(ACCOUNT))
    if not account_orders:
        seed_demo_account(ACCOUNT)
        account_orders = asyncio.run(get_all_orders(ACCOUNT))
    order_id = account_orders[0]["order_id"]
    received = []

    async def reply(account_id, ticket_id, history, linked_order):
        received.append(linked_order)
        return main._text_response(None, "mock", "已找到关联订单", None, ticket_id)

    monkeypatch.setattr(portal.app.state, "ticket_agent", reply)
    payload = {"message": "查询这个订单", "order_id": order_id}
    assert portal.post("/api/customer/tickets", headers=OTHER_CUSTOMER, json=payload).status_code == 404
    response = portal.post("/api/customer/tickets", headers=CUSTOMER, json=payload)
    assert response.status_code == 201
    ticket = wait_for_ticket(portal, response.json()["id"], lambda current: len(current["messages"]) == 2)
    assert ticket["order_id"] == order_id
    assert received == [order_id]


def test_an_unrelated_upstream_order_cannot_be_linked(portal, monkeypatch):
    from backend.app.api import tickets as ticket_api

    class DifferentOrderService:
        async def get_order(self, account_id, order_id):
            return {"order_id": "another-order"}

    monkeypatch.setattr(ticket_api, "get_business_service", DifferentOrderService)
    response = portal.post("/api/customer/tickets", headers=CUSTOMER,
                           json={"message": "核对订单", "order_id": "requested-order"})
    assert response.status_code == 404


def test_staff_takeover_discards_a_late_bot_reply(portal, monkeypatch):
    started = Event()
    release = Event()

    async def delayed_reply(account_id, ticket_id, history, order_id=None):
        started.set()
        await asyncio.to_thread(release.wait, 6)
        return main._text_response(None, "mock", "迟到的机器人回复", None, ticket_id)

    monkeypatch.setattr(portal.app.state, "ticket_agent", delayed_reply)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(create_ticket, portal, "需要客服协助")
        try:
            assert started.wait(4)
            opened = pending.result(timeout=2)
            queue = portal.get("/api/support/tickets", headers=AGENT).json()["tickets"]
            ticket = next(row for row in queue if row["title"] == "需要客服协助")
            assert opened["id"] == ticket["id"]
            claimed = portal.post(f"/api/support/tickets/{ticket['id']}/claim", headers=AGENT)
            assert claimed.status_code == 200
        finally:
            release.set()
        deadline = monotonic() + 5
        while getattr(portal.app.state, "ticket_tasks", set()) and monotonic() < deadline:
            sleep(0.01)
        assert not portal.app.state.ticket_tasks
    final = portal.get(f"/api/customer/tickets/{opened['id']}", headers=CUSTOMER).json()
    assert final["status"] == "assigned"
    assert [message["source"] for message in final["messages"]] == ["customer"]


def test_an_agent_error_retains_the_customer_message_and_queues_handoff(portal, monkeypatch):
    async def failed_reply(*args):
        raise RuntimeError("private upstream error")

    monkeypatch.setattr(portal.app.state, "ticket_agent", failed_reply)
    ticket = create_ticket(portal, "模型不可用时也应保留消息")
    ticket = wait_for_ticket(portal, ticket["id"], lambda current: current["status"] == "waiting")
    assert ticket["status"] == "waiting"
    assert [message["content"] for message in ticket["messages"]] == ["模型不可用时也应保留消息"]


def test_portal_requires_a_personal_staff_configuration(monkeypatch):
    configure_ticket_access(monkeypatch)
    monkeypatch.delenv("STAFF_ACCESS_JSON")
    with pytest.raises(ValueError, match="requires STAFF_ACCESS_JSON"):
        main.create_server()


def test_staff_keys_cannot_share_the_same_assignee_identity(monkeypatch):
    configure_ticket_access(monkeypatch)
    monkeypatch.setenv("STAFF_ACCESS_JSON", json.dumps([
        {"id": "shared-assignee", "api_key": "test-one", "accounts": [ACCOUNT, OTHER_ACCOUNT]},
        {"id": "shared-assignee", "api_key": "test-two", "accounts": [ACCOUNT, OTHER_ACCOUNT]},
    ]))
    with pytest.raises(ValueError, match="unique staff IDs"):
        main.create_server()
