from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from pydantic import ValidationError
from sqlalchemy import insert, select

from backend.business_import import BusinessImport, BusinessImportConflict, import_business_data
from backend.data.orders import OrderStatus
from backend.database import get_engine, orders, products, tracking_events


def _batch(**data):
    return BusinessImport.model_validate(data)


def _order(order_id, **overrides):
    return {
        "order_id": order_id,
        "account_id": "import-customer",
        "product_name": "Import Test Mug",
        "status": "shipped",
        **overrides,
    }


def _event(tracking_number, **overrides):
    return {
        "tracking_number": tracking_number,
        "event_time": "2026-12-06T09:30:00+08:00",
        "status": "in_transit",
        "location": "Test Hub",
        "description": "Package scanned",
        **overrides,
    }


def _product(name, **overrides):
    return {
        "language": "en",
        "name": name,
        "description": "Ceramic cup",
        "cover_image": "https://example.com/mug.png",
        **overrides,
    }


def _rows(table, **keys):
    with get_engine().connect() as conn:
        return conn.execute(select(table).filter_by(**keys)).mappings().all()


def test_replaying_a_mixed_import_preserves_rows_and_timestamps():
    batch = _batch(
        products=[_product("Import Test Mug")],
        orders=[_order("IMPORT-MIXED-1", tracking_number="IMPORT-TRACK-1", created_at=1700000000)],
        tracking_events=[_event("IMPORT-TRACK-1")],
    )
    expected = {"products": 1, "orders": 1, "tracking_events": 1}
    assert import_business_data(batch) == expected
    saved_order, = _rows(orders, order_id="IMPORT-MIXED-1")
    saved_product, = _rows(products, name="Import Test Mug")
    saved_event, = _rows(tracking_events, tracking_number="IMPORT-TRACK-1")
    assert saved_order["status"] == OrderStatus.SHIPPED.value
    assert saved_order["created_at"] == 1700000000
    assert saved_event["event_time"] == 1796520600

    assert import_business_data(batch) == expected
    assert _rows(orders, order_id="IMPORT-MIXED-1") == [saved_order]
    assert _rows(products, name="Import Test Mug") == [saved_product]
    assert _rows(tracking_events, tracking_number="IMPORT-TRACK-1") == [saved_event]


def test_product_and_tracking_updates_preserve_other_rows_with_shared_key_parts():
    initial = _batch(
        products=[_product("Import Multilingual Mug"), _product("Import Multilingual Mug", language="zh")],
        orders=[_order("IMPORT-UPDATES-1", tracking_number="IMPORT-TRACK-UPDATES")],
        tracking_events=[_event("IMPORT-TRACK-UPDATES"), _event("IMPORT-TRACK-UPDATES", location="Second Hub")],
    )
    import_business_data(initial)
    import_business_data(_batch(
        products=[_product("Import Multilingual Mug", description="Updated details")],
        orders=[_order("IMPORT-UPDATES-1", status="Not Shipped", product_name="Updated title")],
        tracking_events=[_event("IMPORT-TRACK-UPDATES", description="Updated scan")],
    ))

    assert {row["language"]: row["description"] for row in _rows(products, name="Import Multilingual Mug")} == {
        "en": "Updated details",
        "zh": "Ceramic cup",
    }
    assert {
        row["location"]: row["description"]
        for row in _rows(tracking_events, tracking_number="IMPORT-TRACK-UPDATES")
    } == {"Test Hub": "Updated scan", "Second Hub": "Package scanned"}
    order, = _rows(orders, order_id="IMPORT-UPDATES-1")
    assert order["product_name"] == "Updated title"
    assert order["status"] == OrderStatus.PENDING.value
    assert order["tracking_number"] == "IMPORT-TRACK-UPDATES"


def test_order_owner_conflict_rolls_back_every_prior_change():
    import_business_data(_batch(orders=[_order("IMPORT-OWNED-1", account_id="Exact-Owner")]))
    with pytest.raises(BusinessImportConflict):
        import_business_data(_batch(
            products=[_product("Import Rollback Mug")],
            orders=[
                _order("IMPORT-ROLLBACK-1"),
                _order("IMPORT-OWNED-1", account_id="exact-owner"),
            ],
        ))

    assert _rows(products, name="Import Rollback Mug") == []
    assert _rows(orders, order_id="IMPORT-ROLLBACK-1") == []
    order, = _rows(orders, order_id="IMPORT-OWNED-1")
    assert order["account_id"] == "Exact-Owner"


def test_tracking_collision_preserves_existing_account_owner():
    tracking = "IMPORT-TRACK-OWNER"
    import_business_data(_batch(orders=[_order("IMPORT-TRACK-OWNER-1", tracking_number=tracking)]))
    with pytest.raises(BusinessImportConflict):
        import_business_data(_batch(orders=[_order("IMPORT-TRACK-OWNER-2", account_id="import-Customer", tracking_number=tracking)]))

    order, = _rows(orders, tracking_number=tracking)
    assert order["order_id"] == "IMPORT-TRACK-OWNER-1"


def test_event_import_rejects_a_tracking_number_already_shared_by_distinct_accounts():
    tracking = "IMPORT-LEGACY-SHARED"
    with get_engine().begin() as conn:
        conn.execute(insert(orders), [
            {**_order("IMPORT-LEGACY-1", account_id="legacy-a"), "tracking_number": tracking, "created_at": 1, "updated_at": 1},
            {**_order("IMPORT-LEGACY-2", account_id="legacy-A"), "tracking_number": tracking, "created_at": 1, "updated_at": 1},
        ])

    with pytest.raises(BusinessImportConflict):
        import_business_data(_batch(tracking_events=[_event(tracking)]))

    assert _rows(tracking_events, tracking_number=tracking) == []


def test_tracking_number_with_history_cannot_be_orphaned_and_reattached_to_another_account():
    tracking = "IMPORT-HISTORIC-TRACK"
    import_business_data(_batch(
        orders=[_order("IMPORT-HISTORIC-OWNER", tracking_number=tracking)],
        tracking_events=[_event(tracking)],
    ))
    with pytest.raises(BusinessImportConflict):
        import_business_data(_batch(orders=[
            _order("IMPORT-HISTORIC-OWNER", tracking_number=None),
            _order("IMPORT-HISTORIC-NEW", account_id="another-customer", tracking_number=tracking),
        ]))

    order, = _rows(orders, tracking_number=tracking)
    assert order["order_id"] == "IMPORT-HISTORIC-OWNER"


def test_completed_refund_cannot_be_overwritten_by_a_stale_order():
    order_id = "IMPORT-REFUNDED-1"
    import_business_data(_batch(orders=[_order(order_id, status="Refunded", reason="Verified refund")]))
    for status in ["shipped", "refunded"]:
        with pytest.raises(BusinessImportConflict):
            import_business_data(_batch(orders=[_order(order_id, status=status, reason="Stale reason")]))

    order, = _rows(orders, order_id=order_id)
    assert order["status"] == OrderStatus.REFUNDED.value
    assert order["reason"] == "Verified refund"


def test_concurrent_retries_do_not_insert_duplicate_product_or_events():
    tracking = "IMPORT-CONCURRENT-TRACK"
    batch = _batch(
        products=[_product("Import Concurrent Mug")],
        orders=[_order("IMPORT-CONCURRENT-ORDER", tracking_number=tracking)],
        tracking_events=[_event(tracking)],
    )
    start = Barrier(2)

    def submit():
        start.wait(timeout=5)
        return import_business_data(batch)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = [executor.submit(submit), executor.submit(submit)]
        assert [result.result(timeout=10) for result in results] == [
            {"products": 1, "orders": 1, "tracking_events": 1},
            {"products": 1, "orders": 1, "tracking_events": 1},
        ]
    assert len(_rows(products, name="Import Concurrent Mug")) == 1
    assert len(_rows(tracking_events, tracking_number=tracking)) == 1


def test_import_validates_status_and_rejects_invalid_order_identifiers():
    with pytest.raises(ValidationError) as error:
        _batch(orders=[_order("", status="processing")])

    assert {issue["loc"] for issue in error.value.errors()} == {
        ("orders", 0, "order_id"),
        ("orders", 0, "status"),
    }


def test_batch_rejects_different_updates_for_the_same_order():
    order_id = "IMPORT-DUPLICATE-ORDER"
    batch = _batch(orders=[_order(order_id, status="shipped"), _order(order_id, status="refunded")])

    with pytest.raises(BusinessImportConflict):
        import_business_data(batch)

    assert _rows(orders, order_id=order_id) == []
