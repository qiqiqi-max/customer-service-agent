import os
import subprocess
from pathlib import Path

import pytest

from backend.tools import mysql_backup


@pytest.fixture(autouse=True)
def native_env(monkeypatch):
    for key in ("CSA_MYSQL_CLIENT", "CSA_MYSQL_DUMP", "CSA_MYSQL_SSL_CA"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CSA_MYSQL_HOST", "127.0.0.1")
    monkeypatch.setenv("CSA_MYSQL_PORT", "13397")
    monkeypatch.setenv("CSA_MYSQL_USER", "csa_app")
    monkeypatch.setenv("CSA_MYSQL_PASSWORD", 'backup #pass;="\\secret"')


@pytest.fixture
def mysql(monkeypatch):
    class Clients:
        dump_status = 0
        restore_status = 0
        unsupported = False
        visible = True
        on_dump = None

        def __init__(self):
            self.calls = []

        def run(self, argv, **options):
            self.calls.append((argv, options))
            if argv[0] != "docker":
                credentials = Path(argv[1].removeprefix("--defaults-file="))
                assert credentials.is_file()
                assert "password" in credentials.read_text(encoding="utf-8")
                assert "CSA_MYSQL_PASSWORD" not in options["env"]
                assert "MYSQL_PWD" not in options["env"]
            assert all("backup #pass" not in arg for arg in argv)
            assert options["stderr"] == subprocess.DEVNULL
            if "mysqldump" in argv:
                options["stdout"].write(b"CREATE TABLE test (id integer);\r\n")
                if self.on_dump:
                    self.on_dump()
                return subprocess.CompletedProcess(argv, self.dump_status)
            if any(arg.startswith("--execute=") for arg in argv):
                status = (
                    b"privileges" if not self.visible else b"unsupported" if self.unsupported else b"ready"
                )
                return subprocess.CompletedProcess(argv, 0, status + b"\r\n")
            if options["stdin"]:
                self.imported = os.read(options["stdin"].fileno(), 1024)
            return subprocess.CompletedProcess(argv, self.restore_status)

    client = Clients()
    monkeypatch.setattr(mysql_backup.subprocess, "run", client.run)
    return client


def backup(path, *connection):
    return mysql_backup.main([*connection, "backup", "--database", "sample", "--output", str(path)])


def restore(path):
    return mysql_backup.main(["restore", "--database", "recovery", "--input", str(path)])


def test_backup_publishes_integral_dump_without_destructive_sql(tmp_path, mysql):
    output = tmp_path / "test.sql"
    assert backup(output) == 0
    assert output.read_bytes().startswith(b"CREATE TABLE")
    assert b"sha256=" in output.read_bytes()
    argv, _ = mysql.calls[-1]
    assert {"--single-transaction", "--quick", "--skip-add-drop-table", "--skip-add-locks",
            "--set-gtid-purged=OFF", "--no-tablespaces"}.issubset(argv)
    assert argv[-1] == "sample"
    assert not any(arg.startswith("--connect-timeout") for arg in argv)
    assert not Path(argv[1].removeprefix("--defaults-file=")).exists()


def test_dump_failure_does_not_publish_partial_file(tmp_path, mysql, capsys):
    mysql.dump_status = 2
    output = tmp_path / "test.sql"
    assert backup(output) == 1
    assert list(tmp_path.iterdir()) == []
    assert "backup #pass" not in capsys.readouterr().err


def test_invalid_source_content_is_rejected_prior_to_dump(tmp_path, mysql):
    mysql.unsupported = True
    assert backup(tmp_path / "test.sql") == 1
    assert not any("mysqldump" in argv for argv, _ in mysql.calls)


def test_missing_schema_metadata_privileges_prevents_dump(tmp_path, mysql, capsys):
    mysql.visible = False
    output = tmp_path / "test.sql"
    assert backup(output) == 1
    assert not output.exists()
    assert "direct" in capsys.readouterr().err.lower()
    assert not any("mysqldump" in argv for argv, _ in mysql.calls)


def test_existing_output_is_preserved(tmp_path, mysql):
    output = tmp_path / "test.sql"
    output.write_bytes(b"existing")
    assert backup(output) == 1
    assert output.read_bytes() == b"existing"
    assert mysql.calls == []


def test_output_created_during_dump_is_preserved(tmp_path, mysql):
    output = tmp_path / "test.sql"
    mysql.on_dump = lambda: output.write_bytes(b"another backup")
    assert backup(output) == 1
    assert output.read_bytes() == b"another backup"
    assert list(tmp_path.iterdir()) == [output]


def test_restore_selects_exact_target_and_checks_locks_and_objects_in_import_session(tmp_path, mysql):
    path = tmp_path / "test.sql"
    assert backup(path) == 0
    assert restore(path) == 0
    argv, _ = mysql.calls[-1]
    assert mysql.imported.startswith(b"CREATE TABLE")
    assert "--database=recovery" in argv
    assert {"--binary-mode", "--local-infile=0", "--skip-reconnect"}.issubset(argv)
    guard = next(arg for arg in argv if arg.startswith("--init-command="))
    for text in ("GET_LOCK(", "INFORMATION_SCHEMA.TABLES", "INFORMATION_SCHEMA.ROUTINES",
                 "INFORMATION_SCHEMA.EVENTS", "INFORMATION_SCHEMA.SCHEMA_PRIVILEGES",
                 "CURRENT_USER()", "partial_revokes"):
        assert text in guard
    assert "--force" not in argv


def test_corrupt_dump_never_opens_mysql_restore_session(tmp_path, mysql, capsys):
    path = tmp_path / "test.sql"
    assert backup(path) == 0
    content = path.read_bytes()
    path.write_bytes(content.replace(b"CREATE", b"DELETE"))
    mysql.calls.clear()
    assert restore(path) == 1
    assert mysql.calls == []
    assert "checksum" in capsys.readouterr().err.lower()


def test_native_credentials_must_be_supplied_by_environment(tmp_path, mysql, monkeypatch, capsys):
    monkeypatch.delenv("CSA_MYSQL_PASSWORD")
    assert backup(tmp_path / "test.sql") == 1
    assert "CSA_MYSQL_PASSWORD" in capsys.readouterr().err
    assert mysql.calls == []


def test_compose_is_non_interactive_and_uses_service_options(tmp_path, mysql):
    assert backup(tmp_path / "test.sql", "--compose", "--env-file", "restore.env",
                  "--project-name", "recovery") == 0
    argv, _ = mysql.calls[-1]
    assert argv[:10] == [
        "docker", "compose", "--env-file", "restore.env", "--project-name", "recovery",
        "exec", "-T", "db", "sh",
    ]
    assert "MYSQL_PASSWORD" in argv[12]
    assert "mysqldump" in argv
