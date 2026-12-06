"""Baseline persistence contract tests for the SQLite reference backend.

These tests define behavior that future database adapters must preserve:
transaction boundaries, row access, integrity constraints, and connection cleanup.
"""
import tempfile
import unittest
from pathlib import Path

from app import database


class SQLitePersistenceContractTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "persistence-contract.db"
        database.init_db()

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()


    def test_initialized_schema_inventory_includes_calendar_protections(self):
        expected_tables = {
            "users",
            "participant_milestones",
            "auth_login_attempts",
            "auth_sessions",
            "paper_accounts",
            "trades",
            "position_groups",
            "copy_relationships",
            "copy_executions",
            "system_safety_state",
            "strategy_knowledge",
            "brain_session_calendars",
            "brain_session_calendar_decisions",
            "brain_session_calendar_audit",
        }
        expected_indexes = {
            "idx_auth_sessions_user",
            "idx_copy_relationships_source",
            "idx_copy_relationships_follower",
            "idx_copy_executions_source_trade",
            "idx_copy_executions_copied_trade",
            "idx_trades_account",
            "idx_trades_status",
            "idx_strategy_knowledge_owner",
            "idx_strategy_knowledge_category",
            "idx_trades_position_group",
            "idx_trades_copy_group",
            "idx_position_groups_account",
        }
        expected_triggers = {
            "trg_brain_calendar_record_immutable",
            "trg_brain_calendar_no_delete",
            "trg_brain_session_calendar_decisions_no_update",
            "trg_brain_session_calendar_decisions_no_delete",
            "trg_brain_session_calendar_audit_no_update",
            "trg_brain_session_calendar_audit_no_delete",
        }

        with database.get_connection() as connection:
            tables = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
            indexes = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
            triggers = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger'"
                ).fetchall()
            }

        self.assertEqual(tables, expected_tables)
        self.assertEqual(indexes, expected_indexes)
        self.assertEqual(triggers, expected_triggers)

    def test_connection_returns_named_rows(self):
        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT 'TaimoBot' AS product_name"
            ).fetchone()

        self.assertEqual(row["product_name"], "TaimoBot")

    def test_context_manager_commits_successful_transaction(self):
        with database.get_connection() as connection:
            connection.execute(
                "INSERT INTO users (user_id, email, password_hash) VALUES (?, ?, ?)",
                ("contract-user-1", "commit@example.com", "test-hash"),
            )

        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT email FROM users WHERE user_id = ?",
                ("contract-user-1",),
            ).fetchone()

        self.assertEqual(row["email"], "commit@example.com")

    def test_context_manager_rolls_back_failed_transaction(self):
        with self.assertRaises(RuntimeError):
            with database.get_connection() as connection:
                connection.execute(
                    "INSERT INTO users (user_id, email, password_hash) VALUES (?, ?, ?)",
                    ("contract-user-2", "rollback@example.com", "test-hash"),
                )
                raise RuntimeError("force rollback")

        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT user_id FROM users WHERE user_id = ?",
                ("contract-user-2",),
            ).fetchone()

        self.assertIsNone(row)

    def test_foreign_key_constraints_are_enforced(self):
        with self.assertRaises(database.sqlite3.IntegrityError):
            with database.get_connection() as connection:
                connection.execute(
                    "INSERT INTO auth_sessions (token_hash, user_id, expires_at) "
                    "VALUES (?, ?, ?)",
                    ("orphan-session", "missing-user", "2099-01-01T00:00:00Z"),
                )

    def test_case_insensitive_email_uniqueness_is_preserved(self):
        with database.get_connection() as connection:
            connection.execute(
                "INSERT INTO users (user_id, email, password_hash) VALUES (?, ?, ?)",
                ("contract-user-3", "CaseSensitive@example.com", "test-hash"),
            )

        with self.assertRaises(database.sqlite3.IntegrityError):
            with database.get_connection() as connection:
                connection.execute(
                    "INSERT INTO users (user_id, email, password_hash) VALUES (?, ?, ?)",
                    ("contract-user-4", "casesensitive@EXAMPLE.com", "test-hash"),
                )

    def test_connection_context_closes_managed_connection(self):
        self.assertEqual(database.open_connection_count(), 0)

        with database.get_connection() as connection:
            self.assertEqual(database.open_connection_count(), 1)
            connection.execute("SELECT 1")

        self.assertEqual(database.open_connection_count(), 0)


if __name__ == "__main__":
    unittest.main()
