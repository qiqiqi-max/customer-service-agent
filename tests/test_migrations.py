import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import create_engine, inspect, text

ROOT = Path(__file__).resolve().parents[1]
ACTOR_COLUMNS = {"approved_by", "rejected_by", "executed_by"}
FAQ_REVIEW_COLUMNS = {"reviewed_by", "reviewed_at"}
TICKET_RUN_COLUMNS = {"question_id", "attempt"}


class TestMigrations(unittest.TestCase):
    def test_fresh_database_upgrades_downgrades_and_upgrades_again(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = str(Path(tmp_dir) / "migrations.sqlite3")
            # No ini file: env.py would otherwise run fileConfig and disable app loggers.
            alembic_config = AlembicConfig()
            alembic_config.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
            with patch("backend.config.database_url", ""), patch("backend.config.conversation_db_path", db_path):
                command.upgrade(alembic_config, "head")
                head_columns = self._columns(db_path, "refund_requests")
                self.assertTrue(FAQ_REVIEW_COLUMNS <= self._columns(db_path, "faq_candidates"))
                self.assertTrue(TICKET_RUN_COLUMNS <= self._columns(db_path, "agent_runs"))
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

    def test_both_previous_branch_heads_upgrade_to_the_shared_head(self):
        for head in ("0009_after_sales_workflow", "0011_agent_operations"):
            with self.subTest(head=head), tempfile.TemporaryDirectory() as tmp:
                path = str(Path(tmp) / "merge.sqlite3")
                cfg = AlembicConfig()
                cfg.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
                with patch("backend.config.database_url", ""), patch("backend.config.conversation_db_path", path):
                    command.upgrade(cfg, head)
                    engine = create_engine(f"sqlite:///{Path(path).as_posix()}")
                    try:
                        with engine.begin() as conn:
                            conn.execute(text("INSERT INTO conversations VALUES ('kept','a','title',1,1)"))
                        command.upgrade(cfg, "head")
                        with engine.connect() as conn:
                            self.assertEqual(conn.scalar(text("SELECT version_num FROM alembic_version")),
                                             "0016_ticket_runs")
                            self.assertEqual(conn.scalar(text("SELECT title FROM conversations WHERE id='kept'")),
                                             "title")
                            self.assertTrue({"managed_staff", "ticket_reply_jobs", "ticket_events", "ticket_ratings",
                                             "staff_passwords", "staff_sessions", "shared_model", "ticket_notes",
                                             "ticket_reads", "reply_feedback"}
                                            <= set(inspect(conn).get_table_names()))
                            self.assertTrue({"refund_id", "priority", "waiting_since"} <= {
                                c["name"] for c in inspect(conn).get_columns("support_tickets")
                            })
                            self.assertTrue(TICKET_RUN_COLUMNS <= {
                                c["name"] for c in inspect(conn).get_columns("agent_runs")
                            })
                    finally:
                        engine.dispose()

    def test_server_migration_preserves_event_logging(self):
        import backend.database as database
        from backend.observability import logger

        with tempfile.TemporaryDirectory() as tmp, patch("backend.config.database_url", ""), patch(
            "backend.config.conversation_db_path", str(Path(tmp) / "startup.sqlite3")
        ), patch.object(logger, "disabled", False):
            database.migrate_database()
            self.assertFalse(logger.disabled)

    def test_unanswered_legacy_tickets_go_to_staff(self):
        cfg = AlembicConfig()
        cfg.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "upgrade.sqlite3")
            with patch("backend.config.database_url", ""), patch("backend.config.conversation_db_path", path):
                command.upgrade(cfg, "head")
                command.downgrade(cfg, "0007_support_tickets")
                engine = create_engine(f"sqlite:///{path}")
                try:
                    with engine.begin() as conn:
                        for tid in ("answered", "unanswered"):
                            conn.execute(text("INSERT INTO conversations VALUES (:id,'a','title',1,1)"), {"id": tid})
                            conn.execute(text("INSERT INTO support_tickets (conversation_id,status) VALUES (:id,'open')"),
                                         {"id": tid})
                            conn.execute(text("INSERT INTO messages VALUES (NULL,:id,'user','hello','{}',1)"), {"id": tid})
                        conn.execute(text("INSERT INTO messages VALUES (NULL,'answered','assistant','ok','{}',2)"))
                    command.upgrade(cfg, "head")
                    with engine.connect() as conn:
                        rows = conn.execute(text("SELECT conversation_id,status FROM support_tickets")).all()
                        self.assertEqual(dict(rows), {"answered": "open", "unanswered": "waiting"})
                        clocks = conn.execute(text("SELECT conversation_id,waiting_since FROM support_tickets")).all()
                        self.assertEqual(dict(clocks), {"answered": None, "unanswered": 1})
                        self.assertEqual(conn.scalar(text("SELECT count(*) FROM messages")), 3)
                        self.assertEqual(conn.scalar(text("SELECT count(*) FROM ticket_reply_jobs")), 0)
                finally:
                    engine.dispose()

    def test_ticket_run_columns_are_added_without_touching_existing_rows(self):
        cfg = AlembicConfig()
        cfg.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "ticket_runs.sqlite3")
            with patch("backend.config.database_url", ""), patch("backend.config.conversation_db_path", path):
                command.upgrade(cfg, "head")
                engine = create_engine(f"sqlite:///{Path(path).as_posix()}")
                try:
                    with engine.begin() as conn:
                        conn.execute(text("INSERT INTO conversations VALUES ('kept-run','a','title',1,1)"))
                        conn.execute(text(
                            "INSERT INTO agent_runs "
                            "(conversation_id,created_at,provider,status,duration_ms,stages) "
                            "VALUES ('kept-run',1,'mock','ok',5,'[]')"
                        ))
                finally:
                    engine.dispose()

                command.downgrade(cfg, "0015_reply_feedback")
                self.assertFalse(TICKET_RUN_COLUMNS & self._columns(path, "agent_runs"))

                command.upgrade(cfg, "head")
                self.assertTrue(TICKET_RUN_COLUMNS <= self._columns(path, "agent_runs"))
                engine = create_engine(f"sqlite:///{Path(path).as_posix()}")
                try:
                    with engine.connect() as conn:
                        row = conn.execute(text(
                            "SELECT question_id,attempt FROM agent_runs WHERE conversation_id='kept-run'"
                        )).one()
                        self.assertEqual(tuple(row), (None, None))
                finally:
                    engine.dispose()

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
