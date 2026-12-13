import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import backend.config as config
import backend.main as main
from backend.database import get_engine, migrate_database


@pytest.fixture
def production_settings(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("STAFF_ACCESS_JSON", json.dumps([
        {"id": "production-test", "api_key": "production-validation-test-key", "accounts": ["test-account"]},
    ]))
    monkeypatch.delenv("CUSTOMER_ACCESS_JSON", raising=False)
    monkeypatch.setattr(config, "database_url", "mysql+pymysql://delivery:test@127.0.0.1/delivery")
    monkeypatch.setattr(config, "mock_mode", False)
    monkeypatch.setattr(config, "business_data_provider", "mysql")


def test_production_refuses_a_shared_key_without_employee_identities(production_settings, monkeypatch):
    monkeypatch.delenv("STAFF_ACCESS_JSON")
    monkeypatch.setattr(main, "api_keys", ["legacy-key-only"])
    with pytest.raises(ValueError, match="STAFF_ACCESS_JSON"):
        main.create_server()


@pytest.mark.parametrize("mode,provider", [(True, "mysql"), (False, "mock")])
def test_production_refuses_demo_settings(production_settings, monkeypatch, mode, provider):
    monkeypatch.setattr(config, "mock_mode", mode)
    monkeypatch.setattr(config, "business_data_provider", provider)
    with pytest.raises(ValueError, match="mock"):
        main.create_server()


def test_production_requires_an_explicit_mysql_database(production_settings, monkeypatch):
    monkeypatch.setattr(config, "database_url", "")
    with pytest.raises(ValueError, match="MySQL"):
        main.create_server()


def test_invalid_release_profile_fails_instead_of_using_development_auth(monkeypatch):
    monkeypatch.setenv("APP_ENV", "productoin")
    with pytest.raises(ValueError, match="APP_ENV"):
        main.create_server()


def test_production_readiness_and_cors_do_not_expose_private_configuration(production_settings, monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("private database details")

    from backend.app.api import health

    monkeypatch.setattr(health, "check_database", unavailable)
    with TestClient(main.create_server().app) as client:
        ready = client.get("/ready")
        assert ready.status_code == 503
        assert ready.json()["detail"]["checks"]["conversation_store"] is False
        assert "private database details" not in ready.text
        cross_origin = client.options("/api/chat", headers={
            "Origin": "https://unrelated.example",
            "Access-Control-Request-Method": "POST",
        })
        assert "access-control-allow-origin" not in cross_origin.headers
        assert client.get("/api/products").status_code == 401


def test_production_never_initializes_an_unmigrated_schema(production_settings, monkeypatch, tmp_path):
    from sqlalchemy import inspect
    from backend.database import init_db
    from backend.production_app import check_migration_head

    monkeypatch.setattr(config, "database_url", f"sqlite:///{tmp_path.as_posix()}/empty.sqlite3")
    init_db()
    assert inspect(get_engine()).get_table_names() == []
    with pytest.raises(RuntimeError, match="migration"):
        check_migration_head()
    assert inspect(get_engine()).get_table_names() == []
    with monkeypatch.context() as development:
        development.setenv("APP_ENV", "development")
        migrate_database()
    check_migration_head()


def test_dedicated_production_factory_requires_the_production_profile(monkeypatch):
    from backend.production_app import create_app

    monkeypatch.setenv("APP_ENV", "development")
    with pytest.raises(ValueError, match="APP_ENV"):
        create_app()


def test_production_migration_rejects_sqlite_before_creating_any_database(production_settings, monkeypatch, tmp_path):
    target = tmp_path / "unexpected.sqlite3"
    monkeypatch.setattr(config, "database_url", f"sqlite:///{target.as_posix()}")
    with pytest.raises(ValueError, match="MySQL"):
        migrate_database()
    assert not target.exists()


def test_native_production_entrypoint_verifies_instead_of_applying_migrations(production_settings, monkeypatch):
    events = []
    app = SimpleNamespace(state=SimpleNamespace(staff_access={"staff"}))
    monkeypatch.setattr(main, "configure_runtime", lambda: None)
    monkeypatch.setattr(main, "create_server", lambda: SimpleNamespace(app=app, run=lambda **kwargs: events.append("serve")))
    monkeypatch.setattr(main, "check_migration_head", lambda: events.append("verify"), raising=False)
    monkeypatch.setattr(main, "migrate_database", lambda: events.append("migrate"))
    main.run_server()
    assert events == ["verify", "serve"]
