from uuid import uuid4

from sqlalchemy import update

from backend import staff_directory
from backend.database import get_engine, support_tickets
from tests.test_support_tickets import (
    ACCOUNT, AGENT, CUSTOMER, OTHER_ACCOUNT, OUTSIDER, TEAMMATE, create_ticket, portal,
)


def _list(client, staff=AGENT, **params):
    result = client.get("/api/support/tickets", headers=staff, params=params)
    assert result.status_code == 200, result.text
    return result.json()["tickets"]


def test_queue_search_unread_and_pagination(portal):
    item = create_ticket(portal, "查件_%特殊符号")
    tid = item["id"]
    first = item["messages"][0]["id"]
    base = f"/api/support/tickets/{tid}"
    assert portal.post(f"/api/customer/tickets/{tid}/handoff", headers=CUSTOMER).is_success
    other = create_ticket(portal, "查件ABC特殊符号")
    assert [row["id"] for row in _list(portal, q="查件_%", limit=1)] == [tid]
    assert _list(portal, q="查件_%", offset=1) == []
    assert _list(portal, q=tid, view="waiting")[0]["id"] == tid
    assert _list(portal, OUTSIDER, q=tid) == []
    assert _list(portal, q=tid, view="mine") == []
    assert portal.post(base + "/claim", headers=AGENT).is_success
    assert _list(portal, q=tid, view="mine")[0]["id"] == tid
    assert _list(portal, TEAMMATE, q=tid, view="mine") == []
    last = portal.post(f"/api/customer/tickets/{tid}/messages", headers=CUSTOMER,
                       json={"message": "补充信息"}).json()["messages"][-1]["id"]
    assert _list(portal, q=tid, view="unread")[0]["unread_count"] == 2
    assert portal.post(base + "/read", headers=AGENT,
                       json={"message_id": other["messages"][0]["id"]}).status_code == 409
    assert portal.post(base + "/read", headers=OUTSIDER, json={"message_id": last}).status_code == 404
    for cursor in (first, last, first):
        result = portal.post(base + "/read", headers=AGENT, json={"message_id": cursor})
        assert result.status_code == 200
    assert result.json()["message_id"] == last
    assert _list(portal, q=tid, view="unread") == []
    assert _list(portal, TEAMMATE, q=tid, view="unread")[0]["unread_count"] == 2
    reply = portal.post(base + "/messages", headers=AGENT, json={"message": "收到"}).json()
    assert portal.post(base + "/read", headers=AGENT,
                       json={"message_id": reply["messages"][-1]["id"]}).status_code == 409


def test_private_collaboration_and_clock(portal):
    tid = create_ticket(portal)["id"]
    base = f"/api/support/tickets/{tid}"
    customer = f"/api/customer/tickets/{tid}"
    assert portal.post(base + "/notes", headers=AGENT, json={"content": "未认领"}).status_code == 409
    assert portal.post(base + "/claim", headers=AGENT).json()["waiting_since"]
    with get_engine().begin() as conn:
        conn.execute(update(support_tickets).where(support_tickets.c.conversation_id == tid).values(waiting_since=123))
    portal.post(customer + "/messages", headers=CUSTOMER, json={"message": "催处理"})
    assert portal.post(base + "/notes", headers=AGENT, json={"content": "  "}).status_code == 422
    changes = [("/notes", {"content": "仅员工查看的记录"}), ("/priority", {"priority": "urgent"}),
               ("/transfer", {"staff_id": "support-teammate", "reason": "待财务核对"})]
    for path, payload in changes:
        for actor, code in [(TEAMMATE, 409), (OUTSIDER, 404), (CUSTOMER, 401)]:
            assert portal.post(base + path, headers=actor, json=payload).status_code == code
        result = portal.post(base + path, headers=AGENT, json=payload)
        assert result.status_code == 200, result.text
        assert result.json()["waiting_since"] == 123
    assert _list(portal, TEAMMATE, q=tid, view="urgent")[0]["assignee_id"] == "support-teammate"
    detail = portal.get(base + "/messages", headers=TEAMMATE).json()
    assert [note["kind"] for note in detail["notes"]] == ["transfer", "note"]
    assert "待财务核对" in detail["notes"][0]["content"]
    assert "仅员工查看" not in str(detail["messages"])
    for url in [customer, customer + "/messages", "/api/customer/tickets"]:
        response = portal.get(url, headers=CUSTOMER)
        assert response.is_success
        for value in ("仅员工查看", "待财务核对", "priority", "waiting_since", "notes", "support-teammate"):
            assert value not in response.text
    assert portal.post(base + "/messages", headers=AGENT, json={"message": "旧负责人"}).status_code == 409
    assert portal.post(base + "/messages", headers=TEAMMATE,
                       json={"message": "已处理"}).json()["waiting_since"] is None
    assert portal.post(base + "/close", headers=TEAMMATE).is_success
    assert portal.post(base + "/notes", headers=TEAMMATE, json={"content": "结单后"}).status_code == 409


def test_transfer_rechecks_managed_permissions(portal):
    tid = create_ticket(portal)["id"]
    base = f"/api/support/tickets/{tid}"
    portal.post(base + "/claim", headers=AGENT)
    target = "target-" + uuid4().hex
    staff_directory.create_staff(target, "agent", [ACCOUNT], "manager")
    ids = portal.get(base + "/team", headers=AGENT).json()["staff_ids"]
    assert target in ids and "support-teammate" in ids
    assert "support-agent" not in ids and "support-outsider" not in ids
    assert portal.get(base + "/team", headers=TEAMMATE).status_code == 409
    for changes in [{"accounts": [OTHER_ACCOUNT]}, {"accounts": [ACCOUNT], "enabled": False}]:
        staff_directory.update_staff(target, changes, "manager")
        assert target not in portal.get(base + "/team", headers=AGENT).json()["staff_ids"]
        for name in (target, "support-agent", "support-outsider", "unknown"):
            assert portal.post(base + "/transfer", headers=AGENT,
                               json={"staff_id": name, "reason": "需要核实"}).status_code == 409
    assert portal.get(base, headers=AGENT).json()["notes"] == []
