import json

from tests.test_support_tickets import (AGENT, CUSTOMER, OTHER_CUSTOMER, OUTSIDER, ACCOUNT,
                                       create_ticket, portal, wait_for_ticket)


def test_dashboard_scopes_traces_and_ratings(portal):
    tid = create_ticket(portal, "订单 private-message-83")["id"]
    wait_for_ticket(portal, tid, lambda t: len(t["messages"]) == 2)
    rating = f"/api/customer/tickets/{tid}/rating"
    assert portal.post(rating, headers=CUSTOMER, json={"score": 5}).status_code == 409
    staff = f"/api/support/tickets/{tid}"
    assert portal.post(staff + "/claim", headers=AGENT).is_success
    assert portal.post(staff + "/close", headers=AGENT).is_success
    assert portal.post(rating, headers=OTHER_CUSTOMER, json={"score": 4}).status_code == 404
    assert portal.post(rating, headers=CUSTOMER, json={"score": 6}).status_code == 422
    assert portal.post(rating, headers=CUSTOMER, json={"score": 5}).is_success
    assert portal.post(rating, headers=CUSTOMER, json={"score": 4}).is_success
    path = f"/api/operations?account_id={ACCOUNT}&days=7"
    assert portal.get(path, headers=OUTSIDER).status_code == 403
    assert portal.get(path, headers=CUSTOMER).status_code == 401
    payload = portal.get(path, headers=AGENT).json()
    assert "private-message" not in json.dumps(payload)
    assert payload["tickets"]["closed"] >= 1
    assert payload["tickets"]["ratings"] == 1 and payload["tickets"]["average"] == 4
    assert len(payload["trend"]) == 7
    trace = next(r for r in payload["recent"] if r["conversation_id"] == tid)
    assert trace["status"] == "ok" and trace["provider"] == "mock"
    assert trace["stages"] and trace["cost_cny"] is None


def test_usage_across_model_rounds(monkeypatch):
    from backend.app.services.traces import Trace

    monkeypatch.setenv("MODEL_PRICING_JSON", '{"deepseek/demo":{"input":2,"output":6}}')
    trace = Trace("deepseek")
    trace.usage({"prompt_tokens": 500, "completion_tokens": 100})
    trace.usage({"prompt_tokens": 500, "completion_tokens": 50})
    assert trace.cost("demo") == 0.0029
    assert trace.cost("unknown") is None
    trace.usage(None)
    assert trace.cost("demo") is None



def test_model_timeout_exhausts_retries_but_staff_can_complete_ticket(monkeypatch, caplog):
    import asyncio
    import time

    from fastapi.testclient import TestClient

    import backend.main as main
    from backend.app.repositories import reply_jobs
    from backend.app.workers import ticket_worker
    from backend import observability
    from backend.tools.reply_handoff_alert import summarize
    from tests.test_support_tickets import configure_ticket_access

    configure_ticket_access(monkeypatch)
    monkeypatch.setattr(ticket_worker, "MODEL_TIMEOUT", 0.05)
    monkeypatch.setattr(ticket_worker, "POLL_SECONDS", 0.03)
    monkeypatch.setattr(reply_jobs, "RETRY_DELAYS", (0, 0))
    app = main.create_server().app
    attempts = []

    async def model_down(*args):
        attempts.append(args[1])
        await asyncio.Event().wait()

    app.state.ticket_agent = model_down
    with TestClient(app) as client:
        monkeypatch.setattr(observability.logger, "propagate", True)
        ticket_ids = []
        for i in range(3):
            tid = create_ticket(client, "isolated-customer-canary")["id"]
            ticket_ids.append(tid)
            ticket = wait_for_ticket(client, tid, lambda t: t["status"] == "waiting")
            assert ticket["handoff_reason"] == "agent_unavailable"
            assert [msg["source"] for msg in ticket["messages"]] == ["customer"]
        assert all(attempts.count(tid) == 3 for tid in ticket_ids)

        path = f"/api/operations?account_id={ACCOUNT}&days=7"
        assert client.get(path, headers=OUTSIDER).status_code == 403
        queue = client.get(path, headers=AGENT).json()["reply_queue"]
        assert queue["failed_last_hour"] == 3
        assert queue["active"] == 0
        assert queue["alerts"] == ["reply_failures"]
        assert "isolated-customer-canary" not in json.dumps(queue)
        assert all(tid not in json.dumps(queue) for tid in ticket_ids)

        staff = f"/api/support/tickets/{ticket_ids[-1]}"
        assert client.post(staff + "/claim", headers=AGENT).is_success
        reply = client.post(staff + "/messages", headers=AGENT, json={"message": "staff fallback"})
        assert reply.json()["messages"][-1]["source"] == "staff"
        assert client.post(staff + "/close", headers=AGENT).json()["status"] == "closed"
        assert len(attempts) == 9

    # Pytest may see the same record via two propagation handlers; count emissions, not handlers.
    emissions = {id(record): record.getMessage() for record in caplog.records
                 if record.name == observability.LOGGER_NAME
                 and "ticket.reply.handoff_required" in record.getMessage()}
    lines = list(emissions.values())
    assert all("isolated-customer-canary" not in line and all(tid not in line for tid in ticket_ids) for line in lines)
    alert = summarize(lines, time.time_ns() // 1_000_000)
    assert alert["count"] == 3 and alert["state"] == "firing"


def test_reply_backlog_excludes_future_retries_and_other_accounts():
    import time

    from sqlalchemy import update

    from backend.app.repositories.operations import overview
    from backend.app.repositories.tickets import create_ticket
    from backend.database import get_engine, ticket_reply_jobs

    stamp = int(time.time())
    account = "isolated-reply-backlog"
    old, _ = create_ticket(account, "older", None)
    future, _ = create_ticket(account, "future", None)
    other, _ = create_ticket("another-account", "outside", None)
    with get_engine().begin() as conn:
        for ticket_id, age in [(old, 70), (future, -200), (other, 600)]:
            conn.execute(update(ticket_reply_jobs).where(ticket_reply_jobs.c.conversation_id == ticket_id)
                         .values(available_at=stamp - age))
    queue = overview(account, 1)["reply_queue"]
    assert queue["active"] == 2
    assert 70 <= queue["oldest_ready_seconds"] < 100
    assert queue["alerts"] == ["reply_queue_wait"]
