from uuid import uuid4

import pytest
from sqlalchemy import func, select

import backend.config as config
from backend.business_services import get_business_service, reset_business_service
from backend.data import orders as order_data
from backend.database import (
    dispose_engines, faq_documents, get_engine, init_db,
    orders, products, tracking_events,
)
from backend.tools.seed_mysql_data import seed


@pytest.fixture
def fresh_database(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "database_url", "")
    monkeypatch.setattr(config, "conversation_db_path", str(tmp_path / "empty.sqlite3"))
    monkeypatch.setattr(config, "mock_mode", False)
    monkeypatch.setattr(config, "business_data_provider", "mysql")
    dispose_engines()
    reset_business_service()
    yield
    reset_business_service()
    dispose_engines()


def counts():
    with get_engine().connect() as conn:
        return {
            table.name: conn.execute(select(func.count()).select_from(table)).scalar_one()
            for table in (products, orders, tracking_events, faq_documents)
        }


def test_production_initialization_creates_no_demo_data(fresh_database):
    init_db()
    assert counts() == {"products": 0, "orders": 0, "tracking_events": 0, "faq_documents": 0}


def test_production_order_reads_and_updates_never_create_orders(fresh_database):
    import asyncio

    async def exercise():
        service = get_business_service()
        account = "new_" + uuid4().hex
        assert await service.get_all_orders(account) == []
        assert await service.get_order(account, account + "_1") is None
        assert await service.get_orders_by_product(account, "unknown") == []
        assert await order_data.update_order_status(
            account, account + "_1", order_data.OrderStatus.REFUNDED,
        ) is False
    asyncio.run(exercise())
    assert counts()["orders"] == 0
    assert counts()["tracking_events"] == 0


@pytest.mark.parametrize("setting", ["mock_mode", "business_data_provider"])
def test_explicit_demo_modes_keep_demo_orders(fresh_database, monkeypatch, setting):
    import asyncio

    monkeypatch.setattr(config, setting, True if setting == "mock_mode" else "mock")
    async def exercise():
        service = get_business_service()
        account = "demo_" + uuid4().hex
        first = await service.get_all_orders(account)
        second = await service.get_all_orders(account)
        assert len(first) == len(second) == 3
        assert first == second
    asyncio.run(exercise())


def test_explicit_seed_cli_is_idempotent_in_production_mode(fresh_database):
    init_db()
    url = str(get_engine().url)
    inserted = seed(url)
    before = counts()
    repeated = seed(url)
    assert inserted["orders"] == 3
    assert inserted["tracking_events"] > 0
    assert all(value == 0 for value in repeated.values())
    assert counts() == before
