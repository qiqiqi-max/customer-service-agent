"""Create and restore logical backups of the application's MySQL schema."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

DATABASE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}")
SYSTEM_DATABASES = {"information_schema", "mysql", "performance_schema", "sys"}

CLIENT_OPTIONS = ("--default-character-set=utf8mb4",)
MYSQL_OPTIONS = (
    "--batch", "--skip-column-names", "--binary-mode", "--local-infile=0", "--skip-reconnect",
    "--connect-timeout=10",
)
DUMP_OPTIONS = (
    "--single-transaction", "--quick", "--hex-blob", "--no-tablespaces",
    "--set-gtid-purged=OFF", "--skip-column-statistics", "--skip-add-drop-table",
    "--skip-add-locks", "--skip-disable-keys", "--skip-triggers", "--skip-routines",
    "--skip-events",
)
SCHEMA_OBJECTS = (
    ("TABLES", "TABLE_SCHEMA"), ("ROUTINES", "ROUTINE_SCHEMA"), ("EVENTS", "EVENT_SCHEMA"),
)
SCHEMA_OBJECT_QUERIES = {
    table: f"SELECT 1 FROM INFORMATION_SCHEMA.{table} WHERE {column} = DATABASE()"
    for table, column in SCHEMA_OBJECTS
}
# MySQL filters metadata by object privileges. Require direct, schema-wide
# grants before treating a missing metadata row as proof of absence.
CURRENT_GRANTEE = (
    "CONCAT(QUOTE(LEFT(CURRENT_USER(), CHAR_LENGTH(CURRENT_USER()) "
    "- CHAR_LENGTH(SUBSTRING_INDEX(CURRENT_USER(), '@', -1)) - 1)), '@', "
    "QUOTE(SUBSTRING_INDEX(CURRENT_USER(), '@', -1)))"
)
METADATA_PRIVILEGES = "PRIVILEGE_TYPE IN ('SELECT', 'TRIGGER', 'EXECUTE', 'EVENT')"
SCHEMA_METADATA_VISIBLE = f"""
(
    EXISTS (
        SELECT 1 FROM INFORMATION_SCHEMA.USER_PRIVILEGES
        WHERE NOT @@GLOBAL.partial_revokes AND BINARY GRANTEE = BINARY {CURRENT_GRANTEE}
          AND {METADATA_PRIVILEGES}
        HAVING COUNT(DISTINCT PRIVILEGE_TYPE) = 4
    )
    OR EXISTS (
        SELECT 1 FROM (
            SELECT COUNT(DISTINCT IF({METADATA_PRIVILEGES}, PRIVILEGE_TYPE, NULL)) AS privilege_count
            FROM INFORMATION_SCHEMA.SCHEMA_PRIVILEGES
            WHERE BINARY GRANTEE = BINARY {CURRENT_GRANTEE}
              AND IF(@@GLOBAL.partial_revokes,
                     BINARY DATABASE() = BINARY TABLE_SCHEMA,
                     BINARY DATABASE() LIKE BINARY TABLE_SCHEMA ESCAPE X'5c')
            GROUP BY BINARY TABLE_SCHEMA
        ) AS matched_grants
        HAVING MIN(privilege_count) = 4
    )
)
"""
UNSUPPORTED_SOURCE = " OR ".join(
    f"EXISTS ({query})"
    for query in (
        SCHEMA_OBJECT_QUERIES["TABLES"] + " AND COALESCE(ENGINE, '') <> 'InnoDB'",
        SCHEMA_OBJECT_QUERIES["ROUTINES"],
        SCHEMA_OBJECT_QUERIES["EVENTS"],
        "SELECT 1 FROM INFORMATION_SCHEMA.TRIGGERS WHERE TRIGGER_SCHEMA = DATABASE()",
        "SELECT 1 FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE "
        "WHERE TABLE_SCHEMA = DATABASE() AND REFERENCED_TABLE_SCHEMA <> TABLE_SCHEMA",
    )
)
SOURCE_PREFLIGHT = (
    f"SELECT CASE WHEN NOT {SCHEMA_METADATA_VISIBLE} THEN 'privileges' "
    f"WHEN {UNSUPPORTED_SOURCE} THEN 'unsupported' ELSE 'ready' END"
)
# The lock and emptiness check run in the importing connection. Invalid JSON
# deliberately makes MySQL close the connection before it reads the dump.
RESTORE_GUARD = (
    f"DO CASE WHEN {SCHEMA_METADATA_VISIBLE} "
    "AND GET_LOCK(SHA2(CONCAT('csa-mysql-restore:', LOWER(DATABASE())), 256), 0) = 1 "
    + "".join(f"AND NOT EXISTS ({query}) " for query in SCHEMA_OBJECT_QUERIES.values())
    + "THEN 1 ELSE JSON_EXTRACT('{}', 'invalid restore destination') END"
)

FOOTER = b"\n-- csa-mysql-backup-v1 sha256="
FOOTER_SIZE = len(FOOTER) + 64 + 1

COMPOSE_CLIENT = r"""
: "${MYSQL_USER:?MYSQL_USER is required in the db service}"
if [ -n "${MYSQL_PASSWORD_FILE:-}" ]; then
    MYSQL_PASSWORD=$(cat -- "$MYSQL_PASSWORD_FILE")
fi
: "${MYSQL_PASSWORD:?MYSQL_PASSWORD is required in the db service}"
newline='
'
carriage_return=$(printf '\r')
case "$MYSQL_USER$MYSQL_PASSWORD" in
    *"$newline"*|*"$carriage_return"*) exit 1 ;;
esac
umask 077
options=$(mktemp)
trap 'rm -f -- "$options"' EXIT
trap 'exit 1' HUP INT TERM
backslash=$(printf '\134')
doublequote=$(printf '\042')
escape_option() { printf "%s" "$1" | sed "s/[$backslash$backslash$doublequote]/$backslash$backslash&/g"; }
printf '[client]\nuser="%s"\npassword="%s"\n' \
    "$(escape_option "$MYSQL_USER")" "$(escape_option "$MYSQL_PASSWORD")" > "$options"
client=$1
shift
unset MYSQL_PWD MYSQL_PASSWORD
MYSQL_TEST_LOGIN_FILE="$options.login" "$client" --defaults-file="$options" "$@"
"""


class BackupError(Exception):
    """A failure described without exposing subprocess output or configuration."""


def _quote_option(value: str) -> str:
    if any(char in value for char in "\r\n\0"):
        raise BackupError("MySQL user and password must each be a single line.")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


@contextmanager
def _clients(args: argparse.Namespace):
    env = os.environ.copy()
    env.pop("MYSQL_PWD", None)
    password = env.pop("CSA_MYSQL_PASSWORD", None)
    if args.compose:
        compose = ["docker", "compose", "--env-file", args.env_file]
        if args.project_name:
            compose.extend(("--project-name", args.project_name))
        shell = [*compose, "exec", "-T", "db", "sh", "-eu", "-c", COMPOSE_CLIENT, "--"]
        connection = ("--protocol=TCP", "--host=127.0.0.1", "--port=3306", "--ssl-mode=REQUIRED")
        yield (
            [*shell, "mysql", *connection, *CLIENT_OPTIONS],
            [*shell, "mysqldump", *connection, *CLIENT_OPTIONS],
            env,
        )
        return

    host = env.get("CSA_MYSQL_HOST")
    user = env.get("CSA_MYSQL_USER")
    if not host or not user or password is None:
        raise BackupError("Set CSA_MYSQL_HOST, CSA_MYSQL_USER, and CSA_MYSQL_PASSWORD.")
    port = env.get("CSA_MYSQL_PORT", "3306")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise BackupError("CSA_MYSQL_PORT must specify a valid TCP port.")
    ca = env.get("CSA_MYSQL_SSL_CA")
    connection = ["--protocol=TCP", f"--host={host}", f"--port={port}"]
    if ca:
        connection.extend(("--ssl-mode=VERIFY_IDENTITY", f"--ssl-ca={ca}"))
    else:
        connection.append("--ssl-mode=REQUIRED")

    with tempfile.TemporaryDirectory(prefix="csa-mysql-") as private_dir:
        options = Path(private_dir) / "client.cnf"
        options.write_text(
            f"[client]\nuser={_quote_option(user)}\npassword={_quote_option(password)}\n",
            encoding="utf-8",
        )
        os.chmod(options, 0o600)
        # MySQL 8.0 reads its login file even with an explicit --defaults-file.
        env["MYSQL_TEST_LOGIN_FILE"] = str(options.with_suffix(".unused"))
        commands = [f"--defaults-file={options}", *connection, *CLIENT_OPTIONS]
        yield (
            [env.get("CSA_MYSQL_CLIENT", "mysql"), *commands],
            [env.get("CSA_MYSQL_DUMP", "mysqldump"), *commands],
            env,
        )


def _hash_dump(stream: BinaryIO, size: int) -> bytes:
    digest = hashlib.sha256()
    stream.seek(0)
    while size:
        block = stream.read(min(size, 1024 * 1024))
        if not block:
            raise BackupError("The dump was truncated while reading it.")
        size -= len(block)
        digest.update(block)
    return digest.hexdigest().encode("ascii")


def _verify_backup(dump: BinaryIO) -> None:
    size = dump.seek(0, os.SEEK_END) - FOOTER_SIZE
    if size <= 0:
        raise BackupError("The input is missing a complete backup checksum.")
    dump.seek(size)
    footer = dump.read(FOOTER_SIZE)
    if footer != FOOTER + _hash_dump(dump, size) + b"\n":
        raise BackupError("The input did not pass the backup checksum.")
    dump.seek(0)


def _backup(output: Path, database: str, mysql: list[str], dump: list[str], env: dict[str, str]) -> None:
    if output.exists() or output.is_symlink():
        raise BackupError("The backup output already exists.")
    preflight = subprocess.run(
        [*mysql, *MYSQL_OPTIONS, f"--database={database}", f"--execute={SOURCE_PREFLIGHT}"],
        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if preflight.returncode:
        raise BackupError("Could not check the source schema. Verify the connection and privileges.")
    status = preflight.stdout.strip()
    if status == b"privileges":
        raise BackupError("The source account requires direct schema-wide SELECT, TRIGGER, EXECUTE, and EVENT grants.")
    if status != b"ready":
        raise BackupError("The source must contain only InnoDB tables without cross-schema references or stored objects.")

    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w+b", suffix=".tmp", prefix=".csa-mysql-",
                                         dir=output.parent, delete=False) as stream:
            temporary = Path(stream.name)
            result = subprocess.run(
                [*dump, *DUMP_OPTIONS, database], env=env, stdin=subprocess.DEVNULL,
                stdout=stream, stderr=subprocess.DEVNULL,
            )
            size = stream.seek(0, os.SEEK_END)
            if result.returncode or size == 0:
                raise BackupError("mysqldump failed. Verify the connection, client version, and source privileges.")
            stream.write(FOOTER + _hash_dump(stream, size) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        # A same-directory hard link publishes the completed file without replacing an existing name.
        try:
            os.link(temporary, output)
        except FileExistsError as error:
            raise BackupError("The backup output already exists.") from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _restore(path: Path, database: str, mysql: list[str], env: dict[str, str]) -> None:
    # The child reads the file descriptor directly. Keep its offset in sync with checksum reads.
    with path.open("rb", buffering=0) as dump:
        _verify_backup(dump)
        result = subprocess.run(
            [*mysql, *MYSQL_OPTIONS, f"--database={database}", f"--init-command={RESTORE_GUARD}"],
            env=env, stdin=dump, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    if result.returncode:
        raise BackupError(
            "Restore stopped. Verify the selected destination exists, is empty and isolated, and the account has "
            "direct schema-wide SELECT, TRIGGER, EXECUTE, EVENT and import privileges. "
            "If import began, the destination may contain partial data."
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compose", action="store_true", help="use MySQL clients in the Compose db service")
    parser.add_argument("--env-file", default=".env.production", help="Compose environment file")
    parser.add_argument("--project-name", help="Compose project name")
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="write a new logical backup")
    backup.add_argument("--database", required=True, help="source database name")
    backup.add_argument("--output", type=Path, required=True, help="new backup file")
    restore = commands.add_parser("restore", help="import a backup into an existing empty database")
    restore.add_argument("--database", required=True, help="existing empty destination database name")
    restore.add_argument("--input", type=Path, required=True, help="backup produced by this command")
    args = parser.parse_args(argv)
    if not DATABASE_NAME.fullmatch(args.database) or args.database.lower() in SYSTEM_DATABASES:
        parser.error("select a non-system database using ASCII letters, digits, '_' or '-'")

    try:
        with _clients(args) as (mysql, dump, env):
            if args.command == "backup":
                _backup(args.output, args.database, mysql, dump, env)
                print("MySQL backup created.")
            else:
                _restore(args.input, args.database, mysql, env)
                print("MySQL restore completed.")
    except BackupError as error:
        print(f"MySQL backup tool: {error}", file=sys.stderr)
        return 1
    except OSError:
        print("MySQL backup tool: could not open the selected file, publish the backup, or start a client.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
