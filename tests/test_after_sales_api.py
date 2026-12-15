import json
import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.engine import Connection

import backend.config as config
import backend.main as main
from backend.audit_store import save_faq_candidate
from backend.business_import import BusinessImport, import_business_data
from backend.data.orders import OrderStatus
from backend.database import get_engine, orders, refund_requests
from tests.test_support_tickets import ACCOUNT, AGENT, CUSTOMER, OTHER_ACCOUNT, OTHER_CUSTOMER, configure_ticket_access
from backend.app.repositories.tickets import create_ticket
from backend.app.services.ticket_events import head, read_events


SUPERVISOR = {"X-API-Key": "after-sales-supervisor-test"}
OTHER_SUPERVISOR = {"X-API-Key": "other-after-sales-supervisor-test"}


@pytest.fixture
def sales_client(monkeypatch):
    configure_ticket_access(monkeypatch)
    monkeypatch.setattr(config, "business_data_provider", "mysql")
    staff = json.loads(os.environ["STAFF_ACCESS_JSON"])
    for identifier, key, account in (
        ("supervisor-sales", SUPERVISOR["X-API-Key"], ACCOUNT),
        ("supervisor-other", OTHER_SUPERVISOR["X-API-Key"], OTHER_ACCOUNT),
    ):
        staff.append({"id": identifier, "api_key": key, "accounts": [account],
                      "can_approve_refunds": True, "can_review_faq": True})
    monkeypatch.setenv("STAFF_ACCESS_JSON", json.dumps(staff))
    with TestClient(main.create_server().app) as client:
        yield client


def linked_ticket(order_id):
    import_business_data(BusinessImport(orders=[{
        "order_id": order_id, "account_id": ACCOUNT, "status": "shipped", "product_name": "售后测试商品",
    }]))
    ticket_id, _ = create_ticket(ACCOUNT, "申请处理售后", order_id)
    return ticket_id


def test_assignee_requests_refund_and_customer_tracks_after_closure(sales_client):
    client = sales_client
    ticket_id = linked_ticket("after-sales-progress")
    path = f"/api/support/tickets/{ticket_id}/refund"
    assert client.post(path, headers=AGENT, json={"reason": "商品损坏"}).status_code == 409
    assert client.post(path, headers=OTHER_SUPERVISOR, json={"reason": "商品损坏"}).status_code == 404
    assert client.post(f"/api/support/tickets/{ticket_id}/claim", headers=AGENT).status_code == 200
    cursor = head()
    submitted = client.post(path, headers=AGENT, json={"reason": "商品损坏"})
    assert submitted.status_code == 200
    refund = submitted.json()["refund"]
    assert refund["status"] == "pending_approval"
    assert refund["requested_by"] == "support-agent"
    assert client.post(path, headers=AGENT, json={"reason": "商品损坏"}).json()["refund"]["id"] == refund["id"]
    queue = "/api/support/after-sales"
    assert client.get(queue, headers=AGENT).json()["refunds"] == []
    assert client.get(queue, headers=OTHER_SUPERVISOR).json()["refunds"] == []
    assert any(row["id"] == refund["id"] for row in client.get(queue, headers=SUPERVISOR).json()["refunds"])

    body = {"account_id": ACCOUNT}
    resource = "/api/refunds/" + refund["id"]
    assert client.post(resource + "/approve", headers=AGENT, json=body).status_code == 403
    assert client.post(resource + "/approve", headers=SUPERVISOR, json=body).status_code == 200
    assert client.post(resource + "/execute", headers=OTHER_SUPERVISOR, json=body).status_code == 403
    assert client.post(resource + "/execute", headers=SUPERVISOR, json=body).status_code == 200
    assert_local_execution_is_unchanged_after_retry(client, refund["id"], resource, body)
    # Link, approve, execute. Retries and rejected actions must not add events.
    assert [row.conversation_id for row in read_events({ACCOUNT}, cursor, head())] == [ticket_id] * 3
    assert not read_events({OTHER_ACCOUNT}, cursor, head())
    assert client.post(f"/api/support/tickets/{ticket_id}/close", headers=AGENT).status_code == 200
    customer_path = f"/api/customer/tickets/{ticket_id}"
    assert client.get(customer_path, headers=OTHER_CUSTOMER).status_code == 404
    ticket = client.get(customer_path, headers=CUSTOMER).json()
    assert ticket["status"] == "closed"
    assert ticket["refund"]["status"] == "executed"
    assert set(ticket["refund"]) == {"id", "order_id", "status", "updated_at", "reviewed_at"}
    history = client.get(queue + "?status=history", headers=SUPERVISOR).json()["refunds"]
    assert any(row["id"] == refund["id"] and row["executed_by"] == "supervisor-sales" for row in history)


def test_failure_review_is_scoped_and_keeps_the_failure_terminal(sales_client):
    client = sales_client
    ticket_id = linked_ticket("after-sales-failure")
    assert client.post(f"/api/support/tickets/{ticket_id}/claim", headers=AGENT).status_code == 200
    request = client.post(f"/api/support/tickets/{ticket_id}/refund", headers=AGENT, json={"reason": "售后申请"})
    refund_id = request.json()["refund"]["id"]
    with get_engine().begin() as conn:
        conn.execute(update(refund_requests).where(refund_requests.c.id == refund_id).values(
            status="failed", failure_reason="internal adapter exception test marker",
        ))
    queue_path = "/api/support/after-sales"
    active = client.get(queue_path, headers=SUPERVISOR).json()["refunds"]
    failed = next(row for row in active if row["id"] == refund_id)
    assert failed["failure_reason"] and "internal adapter exception test marker" not in failed["failure_reason"]
    review_path = f"{queue_path}/refunds/{refund_id}/review-failure"
    assert client.post(review_path, headers=AGENT, json={"note": "已核对"}).status_code == 403
    assert client.post(review_path, headers=OTHER_SUPERVISOR, json={"note": "已核对"}).status_code == 404
    cursor = head()
    review = {"note": "已核对订单，交由售后跟进。"}
    response = client.post(review_path, headers=SUPERVISOR, json=review)
    assert client.post(review_path, headers=SUPERVISOR, json=review).status_code == 200
    assert [row.conversation_id for row in read_events({ACCOUNT}, cursor, head())] == [ticket_id]
    assert response.status_code == 200
    assert response.json()["refund"]["status"] == "failed"
    assert response.json()["refund"]["reviewed_by"] == "supervisor-sales"
    visible = client.get(f"/api/customer/tickets/{ticket_id}", headers=CUSTOMER).json()["refund"]
    assert visible["reviewed_at"] and "review_note" not in visible
    assert all(row["id"] != refund_id for row in client.get(queue_path, headers=SUPERVISOR).json()["refunds"])


def test_faq_work_queue_and_focus_follow_staff_scope(sales_client):
    own = save_faq_candidate(account_id=ACCOUNT, question="自己的待审 FAQ", answer="自己的答复", score=5)
    other = save_faq_candidate(account_id=OTHER_ACCOUNT, question="另一个账号的 FAQ", answer="另一份答复", score=5)
    queue = sales_client.get("/api/support/after-sales", headers=SUPERVISOR).json()
    assert any(item["id"] == own["id"] for item in queue["faq_candidates"])
    assert all(item["id"] != other["id"] for item in queue["faq_candidates"])
    path = "/api/faq-candidates"
    own_focus = sales_client.get(path, params={"account_id": ACCOUNT, "candidate_id": own["id"]}, headers=SUPERVISOR)
    assert [row["id"] for row in own_focus.json()["candidates"]] == [own["id"]]
    foreign_focus = sales_client.get(path, params={"account_id": ACCOUNT, "candidate_id": other["id"]},
                                     headers=SUPERVISOR)
    assert foreign_focus.json()["candidates"] == []


def approved_application(client, order_id):
    ticket_id = linked_ticket(order_id)
    prefix = f"/api/support/tickets/{ticket_id}"
    assert client.post(prefix + "/claim", headers=AGENT).status_code == 200
    response = client.post(prefix + "/refund", headers=AGENT, json={"reason": "执行验收"})
    refund_id = response.json()["refund"]["id"]
    path = "/api/refunds/" + refund_id
    assert client.post(path + "/approve", headers=SUPERVISOR, json={"account_id": ACCOUNT}).status_code == 200
    return refund_id, path


def test_refund_execution_failure_cannot_expose_internal_diagnostics(sales_client, monkeypatch):
    marker = "private execution diagnostic marker"
    refund_id, path = approved_application(sales_client, "after-sales-internal-exception")
    original_execute = Connection.execute

    def failing_update(connection, statement, *args, **kwargs):
        if getattr(statement, "is_update", False) and statement.table.name == "orders":
            raise RuntimeError(marker)
        return original_execute(connection, statement, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Connection, "execute", failing_update)
        response = sales_client.post(path + "/execute", headers=SUPERVISOR, json={"account_id": ACCOUNT})
    assert response.status_code == 409
    assert marker not in response.text
    legacy_detail = sales_client.get(path, headers=AGENT, params={"account_id": ACCOUNT})
    assert legacy_detail.json()["status"] == "failed"
    assert marker not in legacy_detail.text
    with get_engine().begin() as conn:
        conn.execute(update(refund_requests).where(refund_requests.c.id == refund_id).values(failure_reason=marker))
    assert marker not in sales_client.get(path, headers=AGENT, params={"account_id": ACCOUNT}).text


def test_conflicting_order_state_moves_approved_refund_to_failure_review(sales_client):
    order_id = "after-sales-historical-order-state"
    refund_id, path = approved_application(sales_client, order_id)
    with get_engine().begin() as conn:
        conn.execute(update(orders).where(orders.c.order_id == order_id).values(status=OrderStatus.REFUNDED.value))
    cursor = head()
    assert sales_client.post(path + "/execute", headers=SUPERVISOR, json={"account_id": ACCOUNT}).status_code == 409
    queue = sales_client.get("/api/support/after-sales", headers=SUPERVISOR).json()["refunds"]
    refund = next(row for row in queue if row["id"] == refund_id)
    assert refund["status"] == "failed" and refund["failure_reason"]
    assert [row.conversation_id for row in read_events({ACCOUNT}, cursor, head())] == [refund["ticket_id"]]


def test_refund_rejection_and_notification_commit_together(sales_client, monkeypatch):
    from backend.app.services import ticket_events

    ticket = linked_ticket("reject-atomic")
    path = f"/api/support/tickets/{ticket}"
    assert sales_client.post(path + "/claim", headers=AGENT).is_success
    refund = sales_client.post(path + "/refund", headers=AGENT, json={"reason": "售后申请"}).json()["refund"]
    resource = "/api/refunds/" + refund["id"]
    body = {"account_id": ACCOUNT}
    cursor = head()
    publish = ticket_events.publish_many

    def fail_after_insert(conn, ids):
        publish(conn, ids)
        raise RuntimeError("rollback probe")

    with monkeypatch.context() as patch:
        patch.setattr(ticket_events, "publish_many", fail_after_insert)
        with pytest.raises(RuntimeError, match="rollback probe"):
            sales_client.post(resource + "/reject", headers=SUPERVISOR, json=body)
    assert sales_client.get(resource, headers=AGENT, params=body).json()["status"] == "pending_approval"
    assert not read_events({ACCOUNT}, cursor, head())
    assert sales_client.post(resource + "/reject", headers=SUPERVISOR, json=body).is_success
    assert [row.conversation_id for row in read_events({ACCOUNT}, cursor, head())] == [ticket]


@pytest.mark.parametrize("provider", ["local", "database"])
def test_supported_local_aliases_allow_ticket_refunds(sales_client, monkeypatch, provider):
    monkeypatch.setattr(config, "business_data_provider", provider)
    queue = sales_client.get("/api/support/after-sales", headers=SUPERVISOR).json()
    assert queue["refund_supported"] is True


def assert_local_execution_is_unchanged_after_retry(client, refund_id, resource, body):
    with get_engine().connect() as conn:
        key = refund_requests.c.id == refund_id
        original = dict(conn.execute(select(refund_requests).where(key)).mappings().one())
        order_key = (orders.c.order_id == original["order_id"]) & (orders.c.account_id == original["account_id"])
        order = dict(conn.execute(select(orders).where(order_key)).mappings().one())

    assert client.post(resource + "/execute", headers=SUPERVISOR, json=body).status_code == 409
    with get_engine().connect() as conn:
        assert dict(conn.execute(select(refund_requests).where(key)).mappings().one()) == original
        assert dict(conn.execute(select(orders).where(order_key)).mappings().one()) == order
        assert order["status"] == OrderStatus.REFUNDED.value
