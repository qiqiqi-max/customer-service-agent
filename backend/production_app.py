"""Production app factory, with migrations applied by a separate command."""

from fastapi import FastAPI

import backend.config as config
import backend.main as main
from backend.database import check_migration_head


def create_app() -> FastAPI:
    if config.runtime_environment() != "production":
        raise ValueError("The production app factory requires APP_ENV=production.")
    server = main.create_server()
    check_migration_head()
    main.configure_runtime()
    return server.app
