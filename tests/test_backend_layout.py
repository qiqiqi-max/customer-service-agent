from pathlib import Path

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
