"""Run the application for the ticket browser test against a dedicated MySQL schema."""

import json
import os
from pathlib import Path

import uvicorn
from sqlalchemy.engine import make_url


def main() -> None:
    url = os.environ.get("TEST_TICKET_MYSQL_URL")
    if not url:
        raise SystemExit("Set TEST_TICKET_MYSQL_URL to an isolated MySQL test schema.")
    database = make_url(url)
    if database.get_backend_name() != "mysql" or database.database not in {"csa_ticket_test", "csa_test"}:
        raise SystemExit("Use a dedicated MySQL csa_ticket_test or csa_test schema.")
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

    import main as application

    if build := os.environ.get("TICKET_E2E_BUILD_DIR"):
        application.FRONTEND_DIST_DIR = Path(build).resolve()
        application.FRONTEND_ASSETS_DIR = application.FRONTEND_DIST_DIR / "assets"
    application.migrate_database()
    uvicorn.run(application.create_server().app, host="127.0.0.1", port=4187)


if __name__ == "__main__":
    main()
