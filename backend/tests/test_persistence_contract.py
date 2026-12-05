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
