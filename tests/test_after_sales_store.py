import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import func, insert, inspect, select, update
from sqlalchemy.exc import IntegrityError

import backend.config as config
from backend.after_sales_store import get_ticket_refund, list_refund_work, request_ticket_refund, review_refund_failure
from backend.data.refunds import RefundError, approve_refund, create_refund_request, execute_refund, get_refund_request, reject_refund
from backend.database import get_engine, orders, refund_requests
from backend.staff_directory import create_staff, update_staff
from backend.app.repositories.tickets import TicketConflict, TicketNotFound, claim_ticket, close_ticket, create_ticket


def _order(account):
    order_id = f"order_{uuid4().hex}"
    with get_engine().begin() as conn:
        conn.execute(insert(orders).values(
            order_id=order_id, account_id=account, status="已发货", product_name="商品",
            created_at=1, updated_at=1,
        ))
    return order_id


def _assigned_ticket(account, order_id, staff_id="agent"):
    ticket_id, _ = create_ticket(account, "需要售后服务", order_id)
    claim_ticket(ticket_id, frozenset({account}), staff_id)
    return ticket_id


def test_ticket_refund_is_scoped_and_reads_current_canonical_state():
    account = f"customer_{uuid4().hex}"
    scope = frozenset({account})
    order_id = _order(account)
    ticket_id = _assigned_ticket(account, order_id)

    assert get_ticket_refund(ticket_id, scope) is None
    submitted = request_ticket_refund(ticket_id, scope, "agent", "商品损坏")
    repeated = request_ticket_refund(ticket_id, scope, "agent", "另一个原因")
    assert submitted == repeated
    assert submitted["reason"] == "商品损坏"
    assert submitted["requested_by"] == "agent"
    assert submitted["status"] == "pending_approval"
    assert submitted["ticket_id"] == ticket_id

    asyncio.run(approve_refund(account, submitted["id"], "reviewer"))
    asyncio.run(execute_refund(account, submitted["id"], "executor"))
    close_ticket(ticket_id, scope, "agent")
    current = get_ticket_refund(ticket_id, scope)
    assert current["id"] == submitted["id"]
    assert current["status"] == "executed"
    assert current["approved_by"] == "reviewer"
    assert current["executed_by"] == "executor"
    with pytest.raises(TicketNotFound):
        get_ticket_refund(ticket_id, frozenset())
    with pytest.raises(TicketNotFound):
        get_ticket_refund(ticket_id, frozenset({account.upper()}))
    with pytest.raises(TicketConflict):
        request_ticket_refund(ticket_id, scope, "agent", "退款已完成")


def test_ticket_refund_requires_current_assignee_with_a_local_owned_order():
    account = f"customer_{uuid4().hex}"
    staff_id = f"agent_{uuid4().hex}"
    scope = frozenset({account})
    create_staff(staff_id, "agent", [account], "admin")
    order_id = _order(account)
    unassigned, _ = create_ticket(account, "尚待领取", order_id)
    with pytest.raises(TicketConflict):
        request_ticket_refund(unassigned, scope, staff_id, "商品损坏")

    unlinked = _assigned_ticket(account, None, staff_id)
    with pytest.raises(TicketConflict):
        request_ticket_refund(unlinked, scope, staff_id, "商品损坏")

    foreign_order_id = _order(account.upper())
    wrong_order = _assigned_ticket(account, foreign_order_id, staff_id)
    with pytest.raises(RefundError):
        request_ticket_refund(wrong_order, scope, staff_id, "商品损坏")

    claim_ticket(unassigned, scope, staff_id)
    with pytest.raises(TicketConflict):
        request_ticket_refund(unassigned, scope, "other-agent", "商品损坏")
    update_staff(staff_id, {"enabled": False}, "admin")
    with pytest.raises(TicketConflict):
        request_ticket_refund(unassigned, scope, staff_id, "商品损坏")

    with get_engine().connect() as conn:
        assert conn.scalar(select(func.count()).select_from(refund_requests).where(
            refund_requests.c.account_id == account,
        )) == 0


def test_link_failure_rolls_back_canonical_refund():
    account = f"customer_{uuid4().hex}"
    scope = frozenset({account})
    order_id = _order(account)
    ticket_id = _assigned_ticket(account, order_id)
    with get_engine().begin() as conn:
        conn.exec_driver_sql(f"""
            CREATE TRIGGER fail_test_refund_link BEFORE UPDATE OF refund_id ON support_tickets
            WHEN NEW.conversation_id = '{ticket_id}' BEGIN
                SELECT RAISE(ABORT, 'injected link failure');
            END
        """)
    try:
        with pytest.raises(IntegrityError):
            request_ticket_refund(ticket_id, scope, "agent", "商品损坏")
        with get_engine().connect() as conn:
            assert conn.scalar(select(func.count()).select_from(refund_requests).where(
                refund_requests.c.order_id == order_id,
            )) == 0
        assert get_ticket_refund(ticket_id, scope) is None
    finally:
        with get_engine().begin() as conn:
            conn.exec_driver_sql("DROP TRIGGER fail_test_refund_link")


def test_concurrent_ticket_and_legacy_refund_requests_share_one_refund():
    account = f"customer_{uuid4().hex}"
    scope = frozenset({account})
    order_id = _order(account)
    ticket_id = _assigned_ticket(account, order_id)
    start = Barrier(3)

    def ticket_request():
        start.wait(timeout=5)
        return request_ticket_refund(ticket_id, scope, "agent", "商品损坏")

    def legacy_request():
        start.wait(timeout=5)
        return asyncio.run(create_refund_request(account, order_id, "旧入口退款"))

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(request) for request in (ticket_request, ticket_request, legacy_request)]
        refund_ids = {future.result()["id"] for future in futures}

    assert refund_ids == {get_ticket_refund(ticket_id, scope)["id"]}
    with get_engine().connect() as conn:
        assert conn.scalar(select(func.count()).select_from(refund_requests).where(
            refund_requests.c.order_id == order_id,
        )) == 1


def test_queue_includes_unlinked_refunds_and_deduplicates_linked_requests():
    account = f"customer_{uuid4().hex}"
    scope = frozenset({account})
    own_order = _order(account)
    legacy = asyncio.run(create_refund_request(account, own_order, "旧入口退款"))
    ticket_ids = [_assigned_ticket(account, own_order) for _ in range(2)]
    for ticket_id in ticket_ids:
        linked = request_ticket_refund(ticket_id, scope, "agent", "追加说明")
        assert linked["id"] == legacy["id"]
        assert linked["reason"] == "旧入口退款"
        assert linked["requested_by"] is None
        assert get_ticket_refund(ticket_id, scope)["ticket_id"] == ticket_id

    unlinked = asyncio.run(create_refund_request(account, _order(account), "无关联的退款"))
    foreign = asyncio.run(create_refund_request(account.upper(), _order(account.upper()), "他人退款"))
    asyncio.run(approve_refund(account, unlinked["id"], "reviewer"))

    active = {row["id"]: row for row in list_refund_work(scope, "active", 0, 100)}
    assert set(active) == {legacy["id"], unlinked["id"]}
    assert active[legacy["id"]]["ticket_id"] == min(ticket_ids)
    assert active[unlinked["id"]]["ticket_id"] is None
    assert active[unlinked["id"]]["status"] == "approved"
    assert list_refund_work(frozenset(), "active", 0, 100) == []
    pages = [list_refund_work(scope, "active", offset, 1) for offset in range(3)]
    assert {rows[0]["id"] for rows in pages[:2]} == {legacy["id"], unlinked["id"]}
    assert pages[2] == []

    asyncio.run(reject_refund(account, legacy["id"], "reviewer"))
    rejected, = list_refund_work(scope, "history", 0, 100)
    assert rejected["id"] == legacy["id"]
    assert rejected["rejected_by"] == "reviewer"
    assert foreign["id"] not in active


def test_review_is_scoped_idempotent_and_keeps_failure_terminal():
    account = f"customer_{uuid4().hex}"
    scope = frozenset({account})
    order_id = _order(account)
    pending = asyncio.run(create_refund_request(account, order_id, "商品损坏"))
    refund_id = pending["id"]
    with pytest.raises(TicketConflict):
        review_refund_failure(refund_id, scope, "reviewer", "已确认")
    with get_engine().begin() as conn:
        conn.execute(update(refund_requests).where(refund_requests.c.id == refund_id).values(
            status="failed", failure_reason="SQL parameters with private credentials", executed_by="executor",
        ))

    failed, = list_refund_work(scope, "active", 0, 100)
    assert failed["failure_reason"]
    assert "private credentials" not in failed["failure_reason"]
    with pytest.raises(TicketNotFound):
        review_refund_failure(refund_id, frozenset({account.upper()}), "reviewer", "已确认")

    reviewer_id = f"reviewer_{uuid4().hex}"
    create_staff(reviewer_id, "supervisor", [account], "admin")
    update_staff(reviewer_id, {"role": "agent"}, "admin")
    with pytest.raises(TicketConflict):
        review_refund_failure(refund_id, scope, reviewer_id, "已确认")
    update_staff(reviewer_id, {"role": "supervisor"}, "admin")
    reviewed = review_refund_failure(refund_id, scope, reviewer_id, "已确认")
    assert review_refund_failure(refund_id, scope, reviewer_id, "已确认") == reviewed
    with pytest.raises(TicketConflict):
        review_refund_failure(refund_id, scope, reviewer_id, "另一条记录")
    with pytest.raises(TicketConflict):
        review_refund_failure(refund_id, scope, "other-reviewer", "已确认")
    assert reviewed["id"] == refund_id
    assert reviewed["status"] == "failed"
    assert reviewed["reviewed_by"] == reviewer_id
    assert reviewed["reviewed_at"] > 0
    assert reviewed["review_note"] == "已确认"
    assert reviewed["executed_by"] == "executor"
    assert list_refund_work(scope, "active", 0, 100) == []
    assert list_refund_work(scope, "history", 0, 100) == [reviewed]
    legacy = asyncio.run(get_refund_request(account, refund_id))
    assert {"reviewed_by", "reviewed_at", "review_note"}.isdisjoint(legacy)


def test_migration_preserves_previous_refund_rows_and_upgrades_again(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "database_url", f"sqlite:///{(tmp_path / 'migration.sqlite3').as_posix()}")
    migrations = AlembicConfig()
    migrations.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "backend" / "alembic"))
    command.upgrade(migrations, "head")
    command.downgrade(migrations, "0008_managed_staff")
    with get_engine().begin() as conn:
        conn.exec_driver_sql("""
            INSERT INTO orders (order_id, account_id, status, product_name, created_at, updated_at)
            VALUES ('legacy-order', 'legacy-customer', '已发货', '商品', 1, 1)
        """)
        conn.exec_driver_sql("""
            INSERT INTO refund_requests (id, order_id, account_id, status, reason, created_at, updated_at)
            VALUES ('legacy-refund', 'legacy-order', 'legacy-customer', 'failed', '商品损坏', 1, 1)
        """)
    command.upgrade(migrations, "head")
    with get_engine().connect() as conn:
        row = conn.execute(select(refund_requests).where(refund_requests.c.id == "legacy-refund")).mappings().one()
        assert row["status"] == "failed"
        assert row["reason"] == "商品损坏"
        assert row["requested_by"] is None
        assert row["reviewed_by"] is None
        assert row["reviewed_at"] is None
        assert row["review_note"] is None
        assert any(key["referred_table"] == "refund_requests" for key in inspect(conn).get_foreign_keys("support_tickets"))
