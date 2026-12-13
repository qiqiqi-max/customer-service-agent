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
