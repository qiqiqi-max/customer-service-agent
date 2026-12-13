from pathlib import Path
from types import SimpleNamespace

from alembic.script import ScriptDirectory

from backend import config, main
from backend.database import _migration_config


ROOT = Path(__file__).resolve().parents[1]


def test_layout_keeps_runtime_paths_relative_to_checkout(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert config.BASE_DIR == ROOT
    assert main.FRONTEND_DIST_DIR == ROOT / "frontend" / "dist"
    migrations = ScriptDirectory.from_config(_migration_config())
    assert Path(migrations.dir).resolve() == ROOT / "backend" / "alembic"
    assert migrations.get_current_head() is not None


def test_local_launcher_respects_loopback_host_and_workbench_port(monkeypatch):
    options = {}
    app = SimpleNamespace(state=SimpleNamespace(staff_access={"staff"}))
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("_FAAS_RUNTIME_HOST", "127.0.0.1")
    monkeypatch.setenv("_FAAS_RUNTIME_PORT", "8090")
    monkeypatch.setattr(main, "configure_runtime", lambda: None)
    monkeypatch.setattr(main, "migrate_database", lambda: None)
    monkeypatch.setattr(main, "create_server", lambda: SimpleNamespace(app=app, run=options.update))
    main.run_server()
    assert (options["host"], options["port"]) == ("127.0.0.1", 8090)
