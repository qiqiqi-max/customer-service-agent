import asyncio
import json

from tests.test_support_tickets import (AGENT, CUSTOMER, OTHER_CUSTOMER, OUTSIDER, ACCOUNT,
                                       create_ticket, portal, wait_for_ticket)


def test_ticket_windows_are_ordered_private_and_compatible(portal):
    tid = create_ticket(portal)["id"]
    staff = f"/api/support/tickets/{tid}"
    customer = f"/api/customer/tickets/{tid}"
    assert portal.post(staff + "/claim", headers=AGENT).is_success
    for number in range(32):
        assert portal.post(staff + "/messages", headers=AGENT, json={"message": str(number)}).is_success
    full = portal.get(customer, headers=CUSTOMER).json()["messages"]
    recent = portal.get(customer + "/messages", headers=CUSTOMER).json()
    assert recent["messages"] == full[-30:] and recent["has_more"]
    before = recent["messages"][0]["id"]
    older = portal.get(customer + f"/messages?before_id={before}", headers=CUSTOMER).json()
    assert older["messages"] == full[:-30] and not older["has_more"]
    delta = portal.get(staff + f"/messages?after_id={before}&limit=3", headers=AGENT).json()
    assert [m["content"] for m in delta["messages"]] == ["3", "4", "5"]
    assert delta["has_more"] and delta["messages"][0]["author_id"] == "support-agent"
    assert "author_id" not in recent["messages"][0] and "assignee_id" not in recent
    assert portal.get(customer + "/messages?after_id=1&before_id=2", headers=CUSTOMER).status_code == 422
    assert portal.get(customer + "/messages", headers=OTHER_CUSTOMER).status_code == 404
    assert portal.get(staff + "/messages", headers=OUTSIDER).status_code == 404


def test_event_replay_scope_and_status(portal):
    from backend.app.services.ticket_events import read_events, head, stream_events

    cursor = head()
    tid = create_ticket(portal)["id"]
    wait_for_ticket(portal, tid, lambda t: len(t["messages"]) == 2)
    portal.post(f"/api/customer/tickets/{tid}/handoff", headers=CUSTOMER)
    events = read_events({ACCOUNT}, cursor, head())
    assert [row.conversation_id for row in events] == [tid] * 3
    assert not read_events({ACCOUNT.upper()}, cursor, head())
    assert not read_events({"unrelated"}, cursor, head())

    async def replay():
        stream = stream_events({ACCOUNT}, events[1].id)
        try:
            frame = await anext(stream)
            assert f"id: {events[2].id}" in frame
            assert json.loads(frame.split("data: ")[1]) == {"ticket_id": tid}
        finally:
            await stream.aclose()

    asyncio.run(replay())
    assert portal.get("/api/customer/tickets/events", headers=AGENT).status_code == 401
    assert portal.get("/api/support/tickets/events", headers=CUSTOMER).status_code == 401
