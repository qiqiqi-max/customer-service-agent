import json
import time
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import insert

from backend.database import agent_runs, conversations, get_engine, support_tickets
from backend.app.services.traces import STAGE_NAMES
from tests.test_support_tickets import (
    ACCOUNT, AGENT, CUSTOMER, OUTSIDER, create_ticket, portal, wait_for_ticket,
)


RUN_FIELDS = {
    "id", "created_at", "status", "duration_ms", "first_token_ms", "input_tokens",
    "output_tokens", "cost_cny", "question_id", "attempt", "stages",
}
STAGE_FIELDS = {"name", "duration_ms", "ok", "hits", "used"}


def _ticket():
    ticket_id = f"conv_runs_{uuid4().hex}"
    stamp = int(time.time())
    with get_engine().begin() as conn:
        conn.execute(insert(conversations).values(
            id=ticket_id, account_id=ACCOUNT, title="runs", created_at=stamp, updated_at=stamp,
        ))
        conn.execute(insert(support_tickets).values(conversation_id=ticket_id, status="open"))
    return ticket_id


def _run(ticket_id, **values):
    fields = {
        "conversation_id": ticket_id,
        "created_at": int(time.time()),
        "provider": "mock",
        "model": "private-model-name",
        "status": "ok",
        "duration_ms": 25,
        "first_token_ms": 10,
        "input_tokens": 30,
        "output_tokens": 12,
        "cost_cny": Decimal("0.01250000"),
        "stages": "[]",
        "question_id": None,
        "attempt": None,
    }
    fields.update(values)
    with get_engine().begin() as conn:
        return conn.execute(insert(agent_runs).values(**fields)).inserted_primary_key[0]


def test_ticket_runs_requires_staff_and_ticket_scope(portal):
    ticket_id = _ticket()
    url = f"/api/support/tickets/{ticket_id}/runs"
    assert portal.get(url).status_code == 401
    assert portal.get(url, headers=CUSTOMER).status_code == 401
    assert portal.get(url, headers=OUTSIDER).status_code == 404
    assert portal.get(url, params={"limit": 0}, headers=AGENT).status_code == 422
    assert portal.get(url, params={"limit": 21}, headers=AGENT).status_code == 422
    assert portal.get(url, params={"before_id": 0}, headers=AGENT).status_code == 422
    response = portal.get(url, headers=AGENT)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == {"items": [], "has_more": False}


def test_ticket_runs_paginate_newest_first(portal):
    ticket_id = _ticket()
    ids = [_run(ticket_id, created_at=1000 + index, duration_ms=index) for index in range(5)]
    url = f"/api/support/tickets/{ticket_id}/runs"

    first = portal.get(url, params={"limit": 2}, headers=AGENT).json()
    assert [item["id"] for item in first["items"]] == [ids[-1], ids[-2]]
    assert first["has_more"] is True

    second = portal.get(url, params={"limit": 2, "before_id": first["items"][-1]["id"]},
                        headers=AGENT).json()
    assert [item["id"] for item in second["items"]] == [ids[-3], ids[-4]]
    assert second["has_more"] is True

    last = portal.get(url, params={"limit": 2, "before_id": second["items"][-1]["id"]},
                      headers=AGENT).json()
    assert [item["id"] for item in last["items"]] == [ids[0]]
    assert last["has_more"] is False


def test_ticket_runs_use_a_strict_whitelist_projection(portal):
    ticket_id = _ticket()
    stages = [
        {"name": "model", "duration_ms": 12, "ok": True, "model": "private-model-stage",
         "prompt": "private-prompt", "api_key": "sk-secret-value", "params": {"order": "private-id"},
         "output": "private-output"},
        {"name": "tool", "duration_ms": 5, "ok": "yes", "hits": -2, "used": 1,
         "input_json": "private-arguments"},
        {"name": "order_check", "duration_ms": 9, "hits": 3, "used": True},
        "not-a-stage",
        {"name": "illegal_stage", "duration_ms": 1, "secret": "private"},
        {"name": "retrieval", "duration_ms": "bad"},
        {"name": [], "duration_ms": 2},
        {"name": {}, "duration_ms": 3},
        {"name": "memory", "duration_ms": 4, "used": True, "hits": 5},
        {"name": "retrieval", "duration_ms": 6, "hits": 0, "used": True},
    ]
    stages.extend({"name": "model", "duration_ms": 1} for _ in range(30))
    sensitive = _run(
        ticket_id, status="not-a-status", model="private-model-row", stages=json.dumps(stages),
        question_id=17, attempt=2, duration_ms=99,
    )
    broken = _run(ticket_id, status="error", stages="{not json", question_id=None, attempt=None)

    payload = portal.get(f"/api/support/tickets/{ticket_id}/runs", headers=AGENT).json()
    assert payload["has_more"] is False
    assert {item["id"] for item in payload["items"]} == {sensitive, broken}
    rendered = json.dumps(payload)
    for secret in ("private-model-name", "private-model-row", "private-model-stage", "private-prompt",
                   "private-output", "private-arguments", "private-id", "sk-secret-value"):
        assert secret not in rendered

    item = next(row for row in payload["items"] if row["id"] == sensitive)
    assert set(item) == RUN_FIELDS
    assert item["status"] == "unknown"
    assert item["created_at"] == int(item["created_at"]) and item["created_at"] > 0
    assert item["duration_ms"] == 99
    assert item["first_token_ms"] == 10
    assert item["input_tokens"] == 30 and item["output_tokens"] == 12
    assert item["cost_cny"] == 0.0125
    assert item["question_id"] == 17 and item["attempt"] == 2
    assert 1 <= len(item["stages"]) <= 20
    assert all(stage["name"] in STAGE_NAMES for stage in item["stages"])
    assert all(set(stage) <= STAGE_FIELDS for stage in item["stages"])
    assert item["stages"][0] == {"name": "model", "duration_ms": 12, "ok": True}
    assert item["stages"][1] == {"name": "tool", "duration_ms": 5}
    assert item["stages"][2] == {"name": "order_check", "duration_ms": 9}
    assert item["stages"][3] == {"name": "memory", "duration_ms": 4, "used": True}
    assert item["stages"][4] == {"name": "retrieval", "duration_ms": 6, "hits": 0}

    item = next(row for row in payload["items"] if row["id"] == broken)
    assert item["status"] == "error"
    assert item["stages"] == []
    assert item["question_id"] is None and item["attempt"] is None


def test_a_real_ticket_reply_records_its_question_and_attempt(portal):
    created = create_ticket(portal, "请帮我核实物流进度")
    ticket = wait_for_ticket(portal, created["id"], lambda current: len(current["messages"]) == 2)
    question_id = ticket["messages"][0]["id"]

    payload = portal.get(f"/api/support/tickets/{ticket['id']}/runs", headers=AGENT).json()
    assert payload["items"] and payload["has_more"] is False
    run = payload["items"][0]
    assert run["question_id"] == question_id
    assert run["attempt"] == 1
    assert run["status"] == "ok"
    assert run["created_at"] <= int(time.time()) + 5
    assert run["stages"] and {stage["name"] for stage in run["stages"]} <= STAGE_NAMES
    assert "private" not in json.dumps(run)


def test_ticket_context_does_not_attach_to_other_conversations():
    from backend.app.services.traces import Trace, ticket_run

    ticket_id = _ticket()
    other_id = _ticket()
    trace = Trace("mock")
    trace.status = "ok"
    with ticket_run(ticket_id, 23, 4):
        trace.save(other_id)

    with get_engine().connect() as conn:
        row = conn.execute(
            agent_runs.select().where(agent_runs.c.conversation_id == other_id)
        ).mappings().one()
    assert row["question_id"] is None and row["attempt"] is None
