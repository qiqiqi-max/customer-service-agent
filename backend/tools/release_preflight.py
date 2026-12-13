"""Read-only release readiness check for a dedicated loopback MySQL rehearsal database."""

import argparse
import ipaddress
import json
import os
import re
import sys
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError


class PreflightError(ValueError):
    pass


def rehearsal_url(raw: str, confirmed_schema: str):
    if not re.fullmatch(r"csa_release_[a-z0-9_]{1,40}", confirmed_schema):
        raise PreflightError("Use a dedicated csa_release_* rehearsal schema.")
    try:
        url = make_url(raw)
        loopback = ipaddress.ip_address(url.host or "").is_loopback
    except (SQLAlchemyError, ValueError):
        raise PreflightError("Provide a valid MySQL URL with a loopback IP address.") from None
    if (url.drivername != "mysql+pymysql" or not loopback or not url.port
            or url.port in (3306, 33060) or url.database != confirmed_schema
            or url.query or not url.username or url.username.casefold() == "root"):
        raise PreflightError("Require mysql+pymysql, a non-root user, an explicit non-default loopback port, "
                             "the confirmed rehearsal schema and no URL options.")
    return url


def expected_heads():
    migrations = Config()
    migrations.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    return sorted(ScriptDirectory.from_config(migrations).get_heads())


def inspect_rehearsal(raw: str, confirmed_schema: str):
    url = rehearsal_url(raw, confirmed_schema)
    expected = expected_heads()
    if not expected:
        raise PreflightError("No migration heads found in this checkout.")
    from sqlalchemy.pool import NullPool

    engine = create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": 3, "read_timeout": 5})
    try:
        with engine.connect() as conn:
            conn.execute(text("SET SESSION TRANSACTION READ ONLY"))
            if conn.scalar(text("SELECT DATABASE()")) != confirmed_schema:
                raise PreflightError("The server did not select the confirmed rehearsal schema.")
            actual = sorted(MigrationContext.configure(conn).get_current_heads())
    except SQLAlchemyError:
        raise PreflightError("Could not read migration state from the rehearsal schema.") from None
    finally:
        engine.dispose()
    return {"ready": actual == expected, "expected_heads": expected, "observed_heads": actual}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", required=True, help="confirm the dedicated csa_release_* schema")
    args = parser.parse_args(argv)
    try:
        report = inspect_rehearsal(os.environ.get("CSA_RELEASE_DATABASE_URL", ""), args.schema)
    except PreflightError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(report))
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
