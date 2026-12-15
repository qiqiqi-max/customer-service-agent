"""Run the application for the ticket browser test against a dedicated MySQL schema or disposable SQLite database."""

import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from sqlalchemy.engine import make_url


def main() -> None:
    if os.getenv("TEST_TICKET_SQLITE") == "1":
        with tempfile.TemporaryDirectory() as folder:
            run("sqlite:///" + (Path(folder) / "browser.sqlite3").as_posix())
        return
    url = os.environ.get("TEST_TICKET_MYSQL_URL")
    if not url:
        raise SystemExit("Set TEST_TICKET_MYSQL_URL to an isolated MySQL test schema.")
    database = make_url(url)
    if database.get_backend_name() != "mysql" or database.database not in {"csa_ticket_test", "csa_test"}:
        raise SystemExit("Use a dedicated MySQL csa_ticket_test or csa_test schema.")
    run(url)


def run(url: str) -> None:
    customer = os.environ.get("TICKET_E2E_CUSTOMER_KEY", "test-ticket-browser-customer")
    staff = os.environ.get("TICKET_E2E_STAFF_KEY", "test-ticket-browser-staff")
    os.environ.update(
        DATABASE_URL=url,
        MOCK_MODE="True",
        BUSINESS_DATA_PROVIDER="mysql",
        KNOWLEDGE_PROVIDER="mysql",
        CUSTOMER_ACCESS_JSON=json.dumps([{"account_id": "100000", "api_key": customer}]),
        STAFF_ACCESS_JSON=json.dumps([
            {"id": "browser-staff", "accounts": ["100000"], "api_key": staff,
             "can_manage": True, "can_approve_refunds": True, "can_review_faq": True},
        ]),
    )

    import backend.main as application

    if build := os.environ.get("TICKET_E2E_BUILD_DIR"):
        application.FRONTEND_DIST_DIR = Path(build).resolve()
        application.FRONTEND_ASSETS_DIR = application.FRONTEND_DIST_DIR / "assets"
    application.migrate_database()
    from backend.database import write_transaction
    from backend.staff_access import key_digest
    from backend.staff_login import password_hash, set_password
    with write_transaction() as conn:
        set_password(conn, "browser-staff", key_digest(staff).hex(), password_hash("browser-login-password"), temporary=False)
    port = urlsplit(os.environ.get("TICKET_E2E_BASE_URL", "")).port or 4187
    uvicorn.run(application.create_server().app, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
