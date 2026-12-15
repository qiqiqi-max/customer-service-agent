import json

from sqlalchemy import update

from backend.app.services.reply_evidence import evidence
from backend.app.services.ticket_events import head, read_events
from backend.conversation_store import append_message
from backend.database import get_engine, messages
from tests.test_after_sales_api import sales_client, SUPERVISOR, OTHER_SUPERVISOR
from tests.test_support_tickets import (
    ACCOUNT, AGENT, CUSTOMER, OUTSIDER, TEAMMATE, create_ticket, wait_for_ticket,
)


def _answered(client):
    tid = create_ticket(client, "物流进度如何？")["id"]
    item = wait_for_ticket(client, tid, lambda row: len(row["messages"]) > 1)
    return tid, item["messages"][-1]["id"]


def test_ai_feedback_is_scoped_and_never_sent(sales_client):
    client = sales_client
    tid, mid = _answered(client)
    _, foreign = _answered(client)
    public = f"/api/customer/tickets/{tid}"
    ticket = f"/api/support/tickets/{tid}"
    path = ticket + "/ai-review"
    save = f"{path}/{mid}"
    change = {"revision": 0, "verdict": "needs_fix", "reason": "business", "comment": "需重新确认承运方"}
    for actor, status in [(CUSTOMER, 401), (OUTSIDER, 404), (OTHER_SUPERVISOR, 404)]:
        assert client.get(path, headers=actor).status_code == status
        assert client.post(save, headers=actor, json=change).status_code == status
    assert client.post(save, headers=AGENT, json=change).status_code == 409
    assert client.post(ticket + "/claim", headers=AGENT).is_success
    assert client.get(path, headers=AGENT).headers["Cache-Control"] == "no-store"
    assert client.get(path, headers=TEAMMATE).json()["can_review"] is False
    assert client.post(save, headers=TEAMMATE, json=change).status_code == 409
    original = client.get(public, headers=CUSTOMER).json()
    for other in (foreign, original["messages"][0]["id"]):
        assert client.post(f"{path}/{other}", headers=AGENT, json=change).status_code == 404
    for extra in ({"reason": None}, {"comment": " "}, {"revision": True}, {"comment": "a" * 501},
                  {"verdict": "resolved"}, {"author_id": "spoofed"}):
        assert client.post(save, headers=AGENT, json={**change, **extra}).status_code == 422
    assert client.post(save, headers=AGENT, json={"verdict": "resolved", "revision": 0}).status_code == 409
    cursor = head()
    saved = client.post(save, headers=AGENT, json=change).json()
    assert saved["revision"] == 1 and saved["author_id"] == "support-agent"
    assert [row.conversation_id for row in read_events({ACCOUNT}, cursor, head())] == [tid]
    assert client.post(save, headers=SUPERVISOR, json=change).status_code == 409
    assert client.get(public, headers=CUSTOMER).json() == original
    assert client.get(public + "/messages", headers=CUSTOMER).json()["messages"] == original["messages"]
    assert client.get(path, headers=TEAMMATE).json()["items"][0]["feedback"] == saved
    assert client.post(ticket + "/transfer", headers=AGENT, json={
        "staff_id": "support-teammate", "reason": "请继续核实",
    }).is_success
    resolve = {"verdict": "resolved", "revision": 1}
    assert client.post(save, headers=AGENT, json=resolve).status_code == 409
    assert client.post(ticket + "/close", headers=TEAMMATE).is_success
    queue = "/api/support/tickets?status=closed&view=needs_fix&q=" + tid
    assert client.get(queue, headers=TEAMMATE).json()["tickets"][0]["review_pending"] == 1
    assert client.post(save, headers=TEAMMATE, json=resolve).json()["comment"] == change["comment"]
    assert client.get(queue, headers=AGENT).json()["tickets"] == []
    assert client.post(save, headers=SUPERVISOR, json={**change, "revision": 2}).json()["revision"] == 3
    assert change["comment"] not in client.get(public, headers=CUSTOMER).text


def test_review_uses_only_agent_messages_and_stable_cursors(sales_client):
    client = sales_client
    tid, first = _answered(client)
    with get_engine().begin() as conn:
        bad = append_message(conn, tid, "assistant", "旧格式", {})
        conn.execute(update(messages).where(messages.c.id == bad).values(metadata="not-json"))
        append_message(conn, tid, "user", "第二个问题", {"source": "customer"})
        answer = append_message(conn, tid, "assistant", "第二个答案", {"source": "agent"})
        staff = append_message(conn, tid, "assistant", "AI 回复", {"source": "staff"})
    path = f"/api/support/tickets/{tid}/ai-review"
    recent = client.get(path + "?limit=1", headers=SUPERVISOR).json()
    assert recent["has_more"] and recent["items"][0]["question"] == "第二个问题"
    assert recent["items"][0]["evidence"]["retrieval"] == "unknown"
    earlier = client.get(f"{path}?before_id={answer}", headers=SUPERVISOR).json()
    assert not earlier["has_more"] and [item["message_id"] for item in earlier["items"]] == [first]
    for mid, status in ((staff, 404), (bad, 404), (answer, 200)):
        assert client.post(f"{path}/{mid}", headers=SUPERVISOR,
                           json={"verdict": "useful", "revision": 0}).status_code == status
    assert client.get(path + "?only_open=true", headers=SUPERVISOR).json()["items"] == []


def test_evidence_limits_fields_and_redacts_identifiers():
    def project(*details):
        return evidence({"bot_usage": {"action_details": [{"tool_details": list(details)}]}},
                        {"account_id": ACCOUNT, "order_id": "order-private"})
    result = project(
        {"name": "mysql_retrieval", "output": [
            {"question": "如何退货", "answer": ACCOUNT + " 电话 13812345678"},
            {"account_id": "different", "question": "其他客户", "answer": "不可展示"},
        ]},
        {"name": "dify_retrieval", "output": [{"content": "order-private 退货规则", "dataset_id": "内部编号"}]},
        {"name": "order_check", "input": "隐私", "output": {"error": "内部报错"}},
        {"name": "pack_track", "output": [{"customer": "隐私"}]},
        {"name": "other", "output": "未知工具"}, {"name": []}, None,
    )
    assert result["retrieval"] == "hit" and len(result["sources"]) == 2
    assert [item["state"] for item in result["tools"]] == ["failed", "result"]
    payload = json.dumps(result, ensure_ascii=False)
    for value in (ACCOUNT, "13812345678", "order-private", "内部编号", "内部报错", "隐私", "不可展示", "未知工具"):
        assert value not in payload
    assert project({"name": "mysql_retrieval", "output": []})["retrieval"] == "empty"
    assert project({"name": "context_clarification", "output": []})["retrieval"] == "clarify"
    assert project({"name": "dify_retrieval", "output": "bad"})["retrieval"] == "unknown"
