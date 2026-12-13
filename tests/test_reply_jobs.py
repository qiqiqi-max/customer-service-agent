import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

import backend.main as main
from backend.app.repositories import reply_jobs as jobs
from backend.app.repositories import tickets as ticket_store
from backend.database import get_engine
from tests.test_support_tickets import ACCOUNT, configure_ticket_access, wait_for_ticket


def job(mid):
    with get_engine().connect() as conn:
        return conn.execute(text("SELECT * FROM ticket_reply_jobs WHERE message_id=:mid"),
                            {"mid": mid}).mappings().one()


def test_startup_recovers_committed_message(monkeypatch):
    configure_ticket_access(monkeypatch)
    tid, mid = ticket_store.create_ticket(ACCOUNT, "lost?", None)
    with TestClient(main.create_server().app) as client:
        ticket = wait_for_ticket(client, tid, lambda t: len(t["messages"]) == 2)
        assert ticket["messages"][1]["source"] == "agent"
        assert job(mid)["status"] == "completed"


def test_enqueue_failure_rolls_back_message():
    engine = get_engine()

    def fail(conn, cursor, statement, *args):
        if statement.startswith("INSERT INTO ticket_reply_jobs"):
            raise RuntimeError("enqueue failed")

    event.listen(engine, "before_cursor_execute", fail)
    try:
        with pytest.raises(RuntimeError, match="enqueue failed"):
            ticket_store.create_ticket(ACCOUNT, "unique-rollback", None)
    finally:
        event.remove(engine, "before_cursor_execute", fail)
    with engine.connect() as conn:
        assert not conn.scalar(text("SELECT id FROM messages WHERE content='unique-rollback'"))


def check_race(monkeypatch):
    monkeypatch.setattr(jobs, "now", lambda: 100)
    tid, mid = ticket_store.create_ticket(ACCOUNT, "first", None)
    assert job(mid)["status"] == "pending"
    with ThreadPoolExecutor(4) as pool:
        claims = list(pool.map(lambda _: jobs.claim(), range(4)))
    old, = [c for c in claims if c]
    assert old.message_id == mid
    monkeypatch.setattr(jobs, "now", lambda: 190)
    new = jobs.claim()
    assert new.token != old.token
    assert jobs.prepare(old) is None
    jobs.finish(old, main._text_response(None, "mock", "old", None, tid))
    assert job(mid)["status"] == "running"
    reply = main._text_response(None, "mock", "new", None, tid)
    jobs.finish(new, reply)
    jobs.finish(new, reply)
    messages = ticket_store.get_ticket(tid, {ACCOUNT})["messages"]
    assert [m["content"] for m in messages] == ["first", "new"]


def test_lease_race(monkeypatch):
    check_race(monkeypatch)


def test_superseded_and_handoff():
    tid, mid = ticket_store.create_ticket(ACCOUNT, "first", None)
    old = jobs.claim()
    latest = ticket_store.add_customer_message(tid, ACCOUNT, "second")
    assert job(mid)["status"] == "cancelled"
    jobs.finish(old, main._text_response(None, "mock", "late", None, tid))
    current = jobs.claim()
    assert [m["content"] for m in jobs.prepare(current)[1]] == ["first", "second"]
    ticket_store.request_handoff(tid, ACCOUNT)
    assert job(latest)["status"] == "cancelled"
    assert jobs.prepare(current) is None


def test_retry_deadlines_and_handoff(monkeypatch):
    from backend.app.workers.ticket_worker import execute

    async def timeout(*args):
        raise TimeoutError("secret")

    clock = 100
    monkeypatch.setattr(jobs, "now", lambda: clock)
    tid, mid = ticket_store.create_ticket(ACCOUNT, "retry", None)
    for delay in (2, 5, None):
        asyncio.run(execute(jobs.claim(), timeout))
        assert not jobs.claim()
        if delay:
            assert job(mid)["available_at"] == clock + delay
            clock += delay
    record = job(mid)
    assert record["status"] == "failed" and record["attempts"] == 3
    assert "secret" not in record["last_error"]
    assert ticket_store.get_ticket(tid, {ACCOUNT})["handoff_reason"] == "agent_unavailable"


def test_transient_provider_failures_only():
    from urllib.error import HTTPError

    import httpx
    from volcenginesdkarkruntime._exceptions import ArkAPITimeoutError
    from backend.app.workers.ticket_worker import retryable

    for code in (401, 403, 429, 503):
        wrapped = RuntimeError("provider error")
        wrapped.__cause__ = HTTPError("https://example.invalid", code, "", {}, None)
        assert retryable(wrapped) == (code in (429, 503))
    assert retryable(ArkAPITimeoutError(httpx.Request("POST", "https://example.invalid"), "test"))
    assert retryable(asyncio.TimeoutError())
    assert not retryable(ValueError("bad settings"))


def test_final_crash_does_not_trigger_fourth_call(monkeypatch):
    from backend.app.workers.ticket_worker import execute

    async def forbidden(*args):
        pytest.fail("model call limit exceeded")

    clock = 100
    monkeypatch.setattr(jobs, "now", lambda: clock)
    tid, mid = ticket_store.create_ticket(ACCOUNT, "crashes", None)
    for attempt in range(1, 4):
        assert jobs.claim().attempts == attempt
        clock += 90
    asyncio.run(execute(jobs.claim(), forbidden))
    assert job(mid)["status"] == "failed"
    assert ticket_store.get_ticket(tid, {ACCOUNT})["status"] == "waiting"


def test_shutdown_leaves_lease_for_next_server(monkeypatch):
    from threading import Event

    from backend.app.workers import ticket_worker

    started = Event()

    async def delayed(*args):
        started.set()
        await asyncio.Event().wait()

    configure_ticket_access(monkeypatch)
    monkeypatch.setattr(ticket_worker, "SHUTDOWN_GRACE", 0.05)
    monkeypatch.setattr(jobs, "now", lambda: 100)
    tid, mid = ticket_store.create_ticket(ACCOUNT, "restart", None)
    app = main.create_server().app
    app.state.ticket_agent = delayed
    with TestClient(app):
        assert started.wait(3)
    assert job(mid)["status"] == "running"
    monkeypatch.setattr(jobs, "now", lambda: 190)
    with TestClient(main.create_server().app) as client:
        wait_for_ticket(client, tid, lambda t: len(t["messages"]) == 2)
    assert job(mid)["status"] == "completed"
    assert job(mid)["attempts"] == 2


def test_completion_rolls_back_with_reply():
    engine = get_engine()
    tid, mid = ticket_store.create_ticket(ACCOUNT, "atomic", None)
    item = jobs.claim()

    def fail(conn, cursor, statement, *args):
        if statement.startswith("UPDATE ticket_reply_jobs"):
            raise RuntimeError("commit failed")

    reply = main._text_response(None, "mock", "saved", None, tid)
    event.listen(engine, "before_cursor_execute", fail)
    try:
        with pytest.raises(RuntimeError, match="commit failed"):
            jobs.finish(item, reply)
    finally:
        event.remove(engine, "before_cursor_execute", fail)
    assert job(mid)["status"] == "running"
    assert len(ticket_store.get_ticket(tid, {ACCOUNT})["messages"]) == 1
    jobs.finish(item, reply)
    assert len(ticket_store.get_ticket(tid, {ACCOUNT})["messages"]) == 2
