import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import create_engine, inspect

ROOT = Path(__file__).resolve().parents[1]
ACTOR_COLUMNS = {"approved_by", "rejected_by", "executed_by"}
FAQ_REVIEW_COLUMNS = {"reviewed_by", "reviewed_at"}


class TestMigrations(unittest.TestCase):
    def test_fresh_database_upgrades_downgrades_and_upgrades_again(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = str(Path(tmp_dir) / "migrations.sqlite3")
            # No ini file: env.py would otherwise run fileConfig and disable app loggers.
            alembic_config = AlembicConfig()
            alembic_config.set_main_option("script_location", str(ROOT / "alembic"))
            with patch("config.database_url", ""), patch("config.conversation_db_path", db_path):
                command.upgrade(alembic_config, "head")
                head_columns = self._columns(db_path, "refund_requests")
                self.assertTrue(FAQ_REVIEW_COLUMNS <= self._columns(db_path, "faq_candidates"))
                self.assertIn("support_tickets", self._tables(db_path))
                self.assertIn("managed_staff", self._tables(db_path))
                command.downgrade(alembic_config, "0006_faq_reviews")
                self.assertNotIn("support_tickets", self._tables(db_path))
                self.assertNotIn("managed_staff", self._tables(db_path))
                command.downgrade(alembic_config, "-1")
                self.assertFalse(FAQ_REVIEW_COLUMNS & self._columns(db_path, "faq_candidates"))
                command.downgrade(alembic_config, "-1")
                downgraded_columns = self._columns(db_path, "refund_requests")
                command.upgrade(alembic_config, "head")
                reupgraded_columns = self._columns(db_path, "refund_requests")
                self.assertTrue(FAQ_REVIEW_COLUMNS <= self._columns(db_path, "faq_candidates"))
                self.assertIn("support_tickets", self._tables(db_path))
                self.assertIn("managed_staff", self._tables(db_path))

        self.assertTrue(ACTOR_COLUMNS <= head_columns)
        self.assertFalse(ACTOR_COLUMNS & downgraded_columns)
        self.assertTrue(ACTOR_COLUMNS <= reupgraded_columns)

    def _tables(self, db_path: str) -> list[str]:
        engine = create_engine(f"sqlite:///{Path(db_path).as_posix()}")
        try:
            return inspect(engine).get_table_names()
        finally:
            engine.dispose()

    def _columns(self, db_path: str, table_name: str) -> set[str]:
        engine = create_engine(f"sqlite:///{Path(db_path).as_posix()}")
        try:
            return {column["name"] for column in inspect(engine).get_columns(table_name)}
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
