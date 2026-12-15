import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

import backend.main as main
from backend.database import get_engine


ADMIN = {"X-API-Key": "bootstrap-admin-test-key"}
ORDINARY = {"X-API-Key": "ordinary-staff-test-key"}


@pytest.fixture
def admin_client(monkeypatch):
    monkeypatch.setenv("STAFF_ACCESS_JSON", json.dumps([
        {"id": "bootstrap", "api_key": ADMIN["X-API-Key"], "accounts": ["work-account"], "can_manage": True},
        {"id": "existing-agent", "api_key": ORDINARY["X-API-Key"], "accounts": ["work-account"]},
    ]))
    monkeypatch.delenv("CUSTOMER_ACCESS_JSON", raising=False)
    with TestClient(main.create_server().app) as client:
        yield client


def test_managed_employee_role_scope_revocation_and_rotation(admin_client):
    client = admin_client
    path = "/api/admin/staff"
    assert client.get(path, headers=ORDINARY).status_code == 403
    assert client.get(path).status_code == 401
    response = client.post(path, headers=ADMIN, json={
        "id": "new-employee", "role": "agent", "accounts": ["work-account"],
    })
    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    created = response.json()
    token = created["api_key"]
    key = {"X-API-Key": token}
    assert created["staff"]["enabled"] is True
    assert created["staff"]["updated_by"] == "bootstrap"
    listing = client.get(path, headers=ADMIN)
    assert "api_key" not in listing.text
    assert token not in listing.text
    assert client.get("/api/support/tickets", headers=key).json()["staff_id"] == "new-employee"
    assert client.get("/api/conversations", params={"account_id": "work-account"}, headers=key).status_code == 200
    assert client.get("/api/conversations", params={"account_id": "other-account"}, headers=key).status_code == 403
    assert client.post("/api/refunds/unknown/approve", headers=key, json={"account_id": "work-account"}).status_code == 403

    updated = client.patch(path + "/new-employee", headers=ADMIN, json={"role": "supervisor", "accounts": ["other-account"]})
    assert updated.status_code == 200
    assert updated.json()["staff"]["role"] == "supervisor"
    assert client.get("/api/conversations", params={"account_id": "work-account"}, headers=key).status_code == 403
    assert client.get("/api/conversations", params={"account_id": "other-account"}, headers=key).status_code == 200
    authorized_refund = client.post("/api/refunds/unknown/approve", headers=key, json={"account_id": "other-account"})
    assert authorized_refund.status_code == 409

    assert client.patch(path + "/new-employee", headers=ADMIN, json={"enabled": False}).status_code == 200
    assert client.get("/api/support/tickets", headers=key).status_code == 401
    assert client.patch(path + "/new-employee", headers=ADMIN, json={"enabled": True}).status_code == 200
    rotated = client.post(path + "/new-employee/rotate-key", headers=ADMIN)
    fresh_key = rotated.json()["api_key"]
    assert rotated.status_code == 200
    assert fresh_key != token
    assert client.get("/api/support/tickets", headers=key).status_code == 401
    assert client.get("/api/support/tickets", headers={"X-API-Key": fresh_key}).status_code == 200
    with get_engine().connect() as conn:
        record = conn.execute(text("SELECT * FROM managed_staff WHERE id='new-employee'")).one()
        assert fresh_key not in str(record)
        assert token not in str(record)
        assert "api_key" not in {col["name"] for col in inspect(conn).get_columns("managed_staff")}


def test_bootstrap_employee_is_not_overwritten(admin_client):
    payload = {"id": "bootstrap", "role": "supervisor", "accounts": ["work-account"]}
    assert admin_client.post("/api/admin/staff", headers=ADMIN, json=payload).status_code == 409
    assert admin_client.post("/api/admin/staff", headers=ORDINARY, json=payload).status_code == 403


def test_admin_import_authorization_and_commits(admin_client, monkeypatch):
    import backend.config as config

    monkeypatch.setattr(config, "business_data_provider", "mysql")
    path = "/api/admin/business/import"
    payload = {
        "products": [{
            "language": "zh", "name": "导入验收商品", "description": "已登记", "cover_image": "",
        }],
        "orders": [{
            "order_id": "admin-import-order", "account_id": "work-account", "status": "shipped",
            "product_name": "导入验收商品", "tracking_number": "admin-example-tracking",
        }],
        "tracking_events": [{
            "tracking_number": "admin-example-tracking", "event_time": "2026-12-06 09:00:00",
            "status": "运输中", "location": "仓库", "description": "已交承运方",
        }],
    }
    assert admin_client.post(path, headers=ORDINARY, json=payload).status_code == 403
    response = admin_client.post(path, headers=ADMIN, json=payload)
    assert response.status_code == 200, response.text
    assert response.json() == {"products": 1, "orders": 1, "tracking_events": 1}
    with get_engine().connect() as conn:
        assert conn.scalar(text("SELECT COUNT(*) FROM orders WHERE order_id='admin-import-order'")) == 1
        assert conn.scalar(text("SELECT COUNT(*) FROM tracking_events WHERE tracking_number='admin-example-tracking'")) == 1
    monkeypatch.setattr(config, "business_data_provider", "http")
    assert admin_client.post(path, headers=ADMIN, json=payload).status_code == 409


@pytest.mark.parametrize("changes", [{"enabled": False}, {"accounts": ["other-account"]}])
def test_losing_scope_releases_claimed_work(admin_client, changes):
    from backend.app.repositories.tickets import create_ticket
    from backend.app.services.ticket_events import head, read_events

    employee = admin_client.post("/api/admin/staff", headers=ADMIN, json={
        "id": "assignee-test-" + next(iter(changes)), "role": "agent", "accounts": ["work-account"],
    }).json()
    key = {"X-API-Key": employee["api_key"]}
    ticket_id, _ = create_ticket("work-account", "等待再次认领", None)
    path = f"/api/support/tickets/{ticket_id}"
    assert admin_client.post(path + "/claim", headers=key).status_code == 200
    employee_path = "/api/admin/staff/" + employee["staff"]["id"]
    cursor = head()
    assert admin_client.patch(employee_path, headers=ADMIN, json=changes).status_code == 200
    assert [row.conversation_id for row in read_events({"work-account"}, cursor, head())] == [ticket_id]
    waiting = admin_client.get(path, headers=ORDINARY).json()
    assert waiting["status"] == "waiting" and waiting["assignee_id"] is None
    assert admin_client.post(path + "/claim", headers=ORDINARY).status_code == 200


def test_bootstrap_admin_can_provision_staff_for_a_customer_after_startup(monkeypatch):
    monkeypatch.setenv("STAFF_ACCESS_JSON", json.dumps([
        {"id": "bootstrap", "api_key": ADMIN["X-API-Key"], "accounts": ["internal"], "can_manage": True},
    ]))
    monkeypatch.setenv("CUSTOMER_ACCESS_JSON", json.dumps([
        {"account_id": "directory-customer", "api_key": "directory-customer-key"},
    ]))
    with TestClient(main.create_server().app) as client:
        employee = client.post("/api/admin/staff", headers=ADMIN, json={
            "id": "dynamic-coverage", "role": "agent", "accounts": ["directory-customer"],
        })
        assert employee.status_code == 201
        ticket = client.get("/api/customer/tickets", headers={"X-Customer-Key": "directory-customer-key"})
        assert ticket.status_code == 200


def test_import_preserves_the_state_of_an_order_with_approved_refund(admin_client, monkeypatch):
    import asyncio
    import backend.config as config
    from backend.data.refunds import approve_refund, create_refund_request

    monkeypatch.setattr(config, "business_data_provider", "mysql")
    path = "/api/admin/business/import"
    order = {"order_id": "approved-refund-import", "account_id": "work-account",
             "status": "shipped", "product_name": "验收商品"}
    assert admin_client.post(path, headers=ADMIN, json={"orders": [order]}).status_code == 200
    refund = asyncio.run(create_refund_request("work-account", order["order_id"]))
    asyncio.run(approve_refund("work-account", refund["id"], "bootstrap"))
    response = admin_client.post(path, headers=ADMIN, json={"orders": [{**order, "status": "refunded"}]})
    assert response.status_code == 409


def test_tracking_checks_current_ownership_at_event_lookup(admin_client, monkeypatch):
    import asyncio
    import backend.config as config
    from backend.business_services import LocalDatabaseBusinessDataService
    from backend.data import orders
    from backend.data.orders import OrderStatus

    monkeypatch.setattr(config, "business_data_provider", "mysql")
    payload = {
        "orders": [{"order_id": "current-tracking-owner", "account_id": "other-account",
                    "status": "shipped", "product_name": "验收商品", "tracking_number": "tracking-owner-test"}],
        "tracking_events": [{"tracking_number": "tracking-owner-test", "event_time": 1780000000,
                             "status": "运输中", "location": "仓库", "description": "已发货"}],
    }
    assert admin_client.post("/api/admin/business/import", headers=ADMIN, json=payload).status_code == 200

    async def earlier_order_snapshot(*args):
        return {"order_id": "prior-tracking-owner", "status": OrderStatus.SHIPPED.value,
                "tracking_number": "tracking-owner-test"}

    monkeypatch.setattr(orders, "get_order", earlier_order_snapshot)
    response = asyncio.run(LocalDatabaseBusinessDataService().get_tracking("work-account", "prior-tracking-owner"))
    assert response["events"] == []
