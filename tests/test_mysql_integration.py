"""Database integration checks using an empty, dedicated MySQL csa_test schema."""

import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

import backend.config as config
import backend.main as main
from tests.test_after_sales_api import linked_ticket
from tests.test_support_tickets import ACCOUNT, AGENT, TEAMMATE, configure_ticket_access, create_ticket
from backend.conversation_store import ensure_conversation
from backend.data.orders import get_all_orders
from backend.data.refunds import RefundError, approve_refund, create_refund_request, execute_refund
from backend.database import dispose_engines
from tests.fixtures import seed_demo_account


@pytest.fixture(scope="module")
def mysql():
    url = os.getenv("TEST_MYSQL_URL")
    if not url:
        pytest.skip("set TEST_MYSQL_URL to run the real MySQL tests")
    parsed = make_url(url)
    if parsed.get_backend_name() != "mysql" or parsed.database != "csa_test":
        pytest.fail("TEST_MYSQL_URL must identify the dedicated MySQL csa_test database.")
    engine = create_engine(parsed)
    migrations = AlembicConfig()
    migrations.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "backend" / "alembic"))
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(config, "database_url", url)
        monkeypatch.setattr(config, "mock_mode", False)
        monkeypatch.setattr(config, "business_data_provider", "mysql")
        dispose_engines()
        try:
            tables = set(inspect(engine).get_table_names())
            if tables - {"alembic_version"}:
                pytest.fail("TEST_MYSQL_URL must point to an empty schema.")
            with engine.connect() as conn:
                if "alembic_version" in tables and conn.scalar(text("SELECT count(*) FROM alembic_version")):
                    pytest.fail("TEST_MYSQL_URL must point to an unmigrated schema.")
            command.upgrade(migrations, "head")
            yield engine, migrations
            command.downgrade(migrations, "base")
        finally:
            dispose_engines()
            engine.dispose()


def test_mysql_migration_preserves_existing_faq_candidates(mysql):
    engine, migrations = mysql
    command.downgrade(migrations, "0005_refund_actors")
    assert "reviewed_by" not in {column["name"] for column in inspect(engine).get_columns("faq_candidates")}
    with engine.begin() as conn:
        candidate_id = conn.execute(text("""
            INSERT INTO faq_candidates (account_id,question,answer,score,status,created_at)
            VALUES ('integration-customer','legacy question','legacy answer',5,'approved',1)
        """)).lastrowid
    command.upgrade(migrations, "head")
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT status, answer, reviewed_by FROM faq_candidates WHERE id = :id
        """), {"id": candidate_id}).one()
    assert tuple(row) == ("approved", "legacy answer", None)
    assert any(fk["referred_table"] == "conversations" for fk in inspect(engine).get_foreign_keys("faq_candidates"))


def test_mysql_reply_review_serializes_edits_and_preserves_chat(mysql):
    from backend.app.repositories import reply_review, ticket_work, tickets
    from backend.conversation_store import append_message
    from backend.database import get_engine
    from backend.staff_access import StaffPrincipal

    account = "review-mysql"
    staff = StaffPrincipal("review-owner", frozenset({account}), False, False)
    tid, _ = tickets.create_ticket(account, "第一问", None)
    with get_engine().begin() as conn:
        first = append_message(conn, tid, "assistant", "第一答", {"source": "agent"})
        append_message(conn, tid, "user", "第二问", {"source": "customer"})
        second = append_message(conn, tid, "assistant", "第二答", {"source": "agent"})
    tickets.claim_ticket(tid, staff.accounts, staff.id)
    before = tickets.get_ticket(tid, staff.accounts)
    latest = reply_review.page(tid, staff, None, 1, False)
    assert latest["has_more"] and latest["items"][0]["question"] == "第二问"
    assert reply_review.page(tid, staff, second, 1, False)["items"][0]["message_id"] == first
    barrier = Barrier(2)

    def correct(comment):
        barrier.wait(timeout=5)
        try:
            return reply_review.save(tid, staff, first, "needs_fix", "knowledge", comment, 0)
        except tickets.TicketConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        saved = [item for item in pool.map(correct, ("核对保修期", "核对适用型号")) if item]
    assert len(saved) == 1 and saved[0]["revision"] == 1
    assert ticket_work.queue(staff, "active", "needs_fix", tid, 0, 10)[0]["review_pending"] == 1
    flagged = reply_review.page(tid, staff, None, 1, True)
    assert not flagged["has_more"] and flagged["items"][0]["feedback"] == saved[0]
    resolved = reply_review.save(tid, staff, first, "resolved", None, "", 1)
    assert resolved["comment"] == saved[0]["comment"] and resolved["revision"] == 2
    assert not ticket_work.queue(staff, "active", "needs_fix", tid, 0, 10)
    assert tickets.get_ticket(tid, staff.accounts) == before


def test_mysql_transfer_has_one_winner_and_independent_cursors(mysql):
    from backend.app.repositories import ticket_work, tickets
    from backend.staff_access import StaffPrincipal

    accounts = frozenset({"phase6-mysql"})
    owner, first, second = (StaffPrincipal(name, accounts, False, False)
                            for name in ("deskA", "deskB", "deskC"))
    tid, message = tickets.create_ticket("phase6-mysql", "查询订单", "ORD_6%")
    tickets.claim_ticket(tid, accounts, owner.id)
    ticket_work.mark_read(tid, owner, message)
    assert not ticket_work.queue(owner, "active", "unread", tid, 0, 1)
    assert ticket_work.queue(first, "active", "unread", "ORD_6%", 0, 1)[0]["unread_count"] == 1
    barrier = Barrier(2)

    def transfer(target):
        barrier.wait(timeout=5)
        try:
            ticket_work.transfer(tid, owner, (owner, first, second), target.id, "核查")
            return target.id
        except tickets.TicketConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [name for name in pool.map(transfer, (first, second)) if name]
    assert winners == [tickets.get_ticket(tid, accounts)["assignee_id"]]
    assert len(tickets.get_ticket(tid, accounts, include_notes=True)["notes"]) == 1


def test_mysql_ticket_order_and_faq_races(mysql, monkeypatch):
    configure_ticket_access(monkeypatch)
    seed_demo_account("phase5-mysql")
    orders = asyncio.run(get_all_orders("phase5-mysql"))
    from backend.app.repositories import tickets, ticket_reviews

    accounts = frozenset({"phase5-mysql"})
    tid, question = tickets.create_ticket("phase5-mysql", "物流怎么查？", None)
    tickets.claim_ticket(tid, accounts, "phase5-owner")
    barrier = Barrier(2)

    def link(order):
        barrier.wait(timeout=5)
        try:
            tickets.link_order(tid, accounts, "phase5-owner", order["order_id"])
            return order["order_id"]
        except tickets.TicketConflict:
            return None

    with ThreadPoolExecutor(2) as pool:
        winners = [value for value in pool.map(link, orders[:2]) if value]
    assert winners == [tickets.get_ticket(tid, accounts)["order_id"]]
    tickets.add_staff_message(tid, accounts, "phase5-owner", "请查看订单详情。")
    tickets.close_ticket(tid, accounts, "phase5-owner")
    answer = tickets.get_ticket(tid, accounts)["messages"][-1]["id"]

    def submit(_):
        barrier.wait(timeout=5)
        return ticket_reviews.ticket_faq(tid, accounts, "phase5-owner", question, answer, True)

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(submit, range(2))
    assert first == second and first["status"] == "pending_review"


def test_mysql_concurrent_refund_requests_and_execution(mysql):
    account = "integration-refund"
    seed_demo_account(account)

    async def refund_workflow():
        orders = await get_all_orders(account)
        order = next(item for item in orders if item.get("tracking_number"))
        requests = await asyncio.gather(
            create_refund_request(account, order["order_id"]),
            create_refund_request(account, order["order_id"]),
        )
        refund_id = requests[0]["id"]
        assert requests[1]["id"] == refund_id
        await approve_refund(account, refund_id, "integration-reviewer")
        attempts = await asyncio.gather(
            execute_refund(account, refund_id, "integration-executor"),
            execute_refund(account, refund_id, "integration-executor"),
            return_exceptions=True,
        )
        successes = [attempt for attempt in attempts if isinstance(attempt, dict)]
        assert len(successes) == 1
        assert successes[0]["status"] == "executed"
        assert sum(isinstance(attempt, RefundError) for attempt in attempts) == 1
        updated = next(item for item in await get_all_orders(account) if item["order_id"] == order["order_id"])
        assert updated["status"] == "已退款"

    asyncio.run(refund_workflow())


def test_mysql_staff_scope_distinguishes_customer_ids_with_different_case(mysql, monkeypatch):
    own = ensure_conversation(None, "integration-Scope")
    foreign = ensure_conversation(None, "integration-scope")
    monkeypatch.setenv("STAFF_ACCESS_JSON", json.dumps([
        {"id": "integration-agent", "api_key": "integration-agent-key", "accounts": ["integration-Scope"]}
    ]))
    with TestClient(main.create_server().app) as client:
        headers = {"X-API-Key": "integration-agent-key"}
        response = client.get("/api/conversations", params={"account_id": "integration-Scope"}, headers=headers)
        assert response.status_code == 200
        assert [row["id"] for row in response.json()["conversations"]] == [own]
        response = client.get(f"/api/conversations/{foreign}", params={"account_id": "integration-Scope"}, headers=headers)
        assert response.status_code == 404


def test_mysql_concurrent_staff_claims_have_one_winner(mysql, monkeypatch):
    engine, _ = mysql
    configure_ticket_access(monkeypatch)
    with TestClient(main.create_server().app) as client:
        ticket = create_ticket(client, "并发认领工单")
        path = f"/api/support/tickets/{ticket['id']}/claim"
        start = Barrier(2)

        def claim(headers):
            start.wait(timeout=5)
            return client.post(path, headers=headers)

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = list(pool.map(claim, (AGENT, TEAMMATE)))
        assert sorted(result.status_code for result in attempts) == [200, 409]
        winner = next(result.json()["assignee_id"] for result in attempts if result.status_code == 200)
        with engine.connect() as conn:
            record = conn.execute(text(
                "SELECT status, assignee_id FROM support_tickets WHERE conversation_id = :id"
            ), {"id": ticket["id"]}).one()
        assert tuple(record) == ("assigned", winner)


def test_mysql_two_tickets_link_one_active_refund(mysql, monkeypatch):
    from backend.app.repositories.tickets import create_ticket as persist_ticket
    from backend.app.services.ticket_events import head, read_events

    engine, _ = mysql
    configure_ticket_access(monkeypatch)
    order_id = "mysql-after-sales-race"
    first = linked_ticket(order_id)
    second, _ = persist_ticket(ACCOUNT, "同一订单的另一个工单", order_id)
    with TestClient(main.create_server().app) as client:
        for ticket_id in (first, second):
            assert client.post(f"/api/support/tickets/{ticket_id}/claim", headers=AGENT).status_code == 200
        gate = Barrier(2)

        def apply(ticket_id):
            gate.wait(timeout=5)
            return client.post(f"/api/support/tickets/{ticket_id}/refund", headers=AGENT, json={"reason": "订单售后"})

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(apply, (first, second)))
        assert [response.status_code for response in results] == [200, 200]
        ids = {response.json()["refund"]["id"] for response in results}
        assert len(ids) == 1
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM refund_requests WHERE order_id=:order"), {"order": order_id}) == 1
        cursor = head()
        asyncio.run(approve_refund(ACCOUNT, ids.pop(), "integration-reviewer"))
        end = head()
        assert [row.conversation_id for row in read_events({ACCOUNT}, cursor, end)] == sorted([first, second])
        assert not read_events({ACCOUNT.upper()}, cursor, end)


def test_mysql_production_factory_serves_current_schema_with_scoped_access(mysql, monkeypatch):
    from backend.production_app import create_app

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("STAFF_ACCESS_JSON", json.dumps([{
        "id": "delivery-test", "api_key": "isolated-delivery-test-key", "accounts": ["delivery-account"],
        "can_manage": True,
    }]))
    monkeypatch.setenv("CUSTOMER_ACCESS_JSON", json.dumps([{
        "account_id": "delivery-account", "api_key": "isolated-delivery-customer-key",
    }]))
    with TestClient(create_app()) as client:
        assert client.get("/ready").json()["status"] == "ready"
        assert client.get("/api/admin/staff").status_code == 401
        assert client.get("/api/admin/staff", headers={"X-API-Key": "isolated-delivery-test-key"}).status_code == 200
        assert client.get("/api/customer/tickets", headers={"X-Customer-Key": "isolated-delivery-customer-key"}).status_code == 200


def test_mysql_concurrent_reply_claims_and_lease_recovery(mysql, monkeypatch):
    from tests.test_reply_jobs import check_race

    check_race(monkeypatch)
