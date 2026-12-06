"""Regression tests for startup data migrations that must preserve user history."""
import sqlite3
import unittest

from app.database import (
    migrate_account_risk_profiles,
    migrate_participant_milestones,
    migrate_copy_execution_leases,
)


class StartupDataMigrationTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row

    def tearDown(self):
        self.connection.close()

    def test_risk_profile_backfill_classifies_only_unset_profiles(self):
        self.connection.execute(
            """
            CREATE TABLE paper_accounts (
                account_id TEXT PRIMARY KEY,
                starting_balance REAL NOT NULL,
                risk_profile TEXT
            )
            """
        )
        self.connection.executemany(
            """
            INSERT INTO paper_accounts (account_id, starting_balance, risk_profile)
            VALUES (?, ?, ?)
            """,
            [
                ("starter", 4999.99, None),
                ("standard", 5000, ""),
                ("premium", 25000, None),
                ("chosen", 1000, "CUSTOM_REVIEWED"),
            ],
        )

        migrate_account_risk_profiles(self.connection)
        migrate_account_risk_profiles(self.connection)

        rows = {
            row["account_id"]: row["risk_profile"]
            for row in self.connection.execute(
                "SELECT account_id, risk_profile FROM paper_accounts"
            )
        }
        self.assertEqual(rows, {
            "starter": "STARTER",
            "standard": "STANDARD",
            "premium": "PREMIUM",
            "chosen": "CUSTOM_REVIEWED",
        })

    def test_milestone_backfill_uses_earliest_successful_trade_and_preserves_existing_date(self):
        self.connection.executescript(
            """
            CREATE TABLE users (
                user_id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL
            );
            CREATE TABLE participant_milestones (
                user_id TEXT PRIMARY KEY,
                joined_at TEXT NOT NULL,
                first_trade_at TEXT
            );
            CREATE TABLE paper_accounts (
                account_id TEXT PRIMARY KEY,
                owner_user_id TEXT
            );
            CREATE TABLE trades (
                trade_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                status TEXT NOT NULL,
                opened_at TEXT,
                created_at TEXT NOT NULL
            );
            """
        )
        self.connection.execute(
            "INSERT INTO users (user_id, created_at) VALUES (?, ?)",
            ("user-1", "2026-01-01T00:00:00Z"),
        )
        self.connection.execute(
            "INSERT INTO paper_accounts (account_id, owner_user_id) VALUES (?, ?)",
            ("account-1", "user-1"),
        )
        self.connection.executemany(
            """
            INSERT INTO trades (trade_id, account_id, status, opened_at, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                ("later", "account-1", "CLOSED", "2026-02-03T00:00:00Z", "2026-02-03T00:00:00Z"),
                ("earlier", "account-1", "OPEN", "2026-02-01T00:00:00Z", "2026-02-01T00:00:00Z"),
                ("rejected", "account-1", "REJECTED", "2026-01-15T00:00:00Z", "2026-01-15T00:00:00Z"),
            ],
        )

        migrate_participant_milestones(self.connection)
        row = self.connection.execute(
            "SELECT joined_at, first_trade_at FROM participant_milestones WHERE user_id = ?",
            ("user-1",),
        ).fetchone()
        self.assertEqual(row["joined_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(row["first_trade_at"], "2026-02-01T00:00:00Z")

        # Once a milestone is recorded, a later startup must not rewrite it.
        self.connection.execute(
            "UPDATE participant_milestones SET first_trade_at = ? WHERE user_id = ?",
            ("2026-01-31T12:00:00Z", "user-1"),
        )
        migrate_participant_milestones(self.connection)
        preserved = self.connection.execute(
            "SELECT first_trade_at FROM participant_milestones WHERE user_id = ?",
            ("user-1",),
        ).fetchone()
        self.assertEqual(preserved["first_trade_at"], "2026-01-31T12:00:00Z")


    def test_copy_lease_migration_expires_only_unclaimed_pending_rows(self):
        self.connection.execute(
            """
            CREATE TABLE copy_executions (
                execution_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                lease_token TEXT,
                lease_expires_at TEXT
            )
            """
        )
        self.connection.executemany(
            """
            INSERT INTO copy_executions (
                execution_id, status, lease_token, lease_expires_at
            ) VALUES (?, ?, ?, ?)
            """,
            [
                ("legacy-pending", "PENDING", None, None),
                ("claimed-pending", "PENDING", "worker-token", "2099-01-01T00:00:00Z"),
                ("failed-unclaimed", "FAILED", None, None),
            ],
        )

        migrate_copy_execution_leases(self.connection)
        legacy = self.connection.execute(
            "SELECT lease_token, lease_expires_at FROM copy_executions "
            "WHERE execution_id = 'legacy-pending'"
        ).fetchone()
        claimed = self.connection.execute(
            "SELECT lease_token, lease_expires_at FROM copy_executions "
            "WHERE execution_id = 'claimed-pending'"
        ).fetchone()
        failed = self.connection.execute(
            "SELECT lease_token, lease_expires_at FROM copy_executions "
            "WHERE execution_id = 'failed-unclaimed'"
        ).fetchone()

        self.assertIsNone(legacy["lease_token"])
        self.assertIsNotNone(legacy["lease_expires_at"])
        self.assertEqual(claimed["lease_token"], "worker-token")
        self.assertEqual(claimed["lease_expires_at"], "2099-01-01T00:00:00Z")
        self.assertIsNone(failed["lease_expires_at"])

        # Re-running startup migration must not steal or shorten a live lease.
        migrate_copy_execution_leases(self.connection)
        claimed_after_restart = self.connection.execute(
            "SELECT lease_token, lease_expires_at FROM copy_executions "
            "WHERE execution_id = 'claimed-pending'"
        ).fetchone()
        self.assertEqual(claimed_after_restart["lease_token"], "worker-token")
        self.assertEqual(
            claimed_after_restart["lease_expires_at"],
            "2099-01-01T00:00:00Z",
        )


    def test_copy_lease_migration_adds_missing_columns_to_legacy_table(self):
        self.connection.execute(
            """
            CREATE TABLE copy_executions (
                execution_id TEXT PRIMARY KEY,
                status TEXT NOT NULL
            )
            """
        )
        self.connection.executemany(
            "INSERT INTO copy_executions (execution_id, status) VALUES (?, ?)",
            [
                ("legacy-pending", "PENDING"),
                ("legacy-failed", "FAILED"),
            ],
        )

        migrate_copy_execution_leases(self.connection)

        columns = {
            row["name"]
            for row in self.connection.execute(
                "PRAGMA table_info(copy_executions)"
            )
        }
        self.assertIn("lease_token", columns)
        self.assertIn("lease_expires_at", columns)

        rows = {
            row["execution_id"]: row
            for row in self.connection.execute(
                "SELECT execution_id, lease_token, lease_expires_at "
                "FROM copy_executions"
            )
        }
        self.assertIsNone(rows["legacy-pending"]["lease_token"])
        self.assertIsNotNone(rows["legacy-pending"]["lease_expires_at"])
        self.assertIsNone(rows["legacy-failed"]["lease_token"])
        self.assertIsNone(rows["legacy-failed"]["lease_expires_at"])

        # A second startup must safely recognize the columns already exist.
        migrate_copy_execution_leases(self.connection)
        columns_after_restart = {
            row["name"]
            for row in self.connection.execute(
                "PRAGMA table_info(copy_executions)"
            )
        }
        self.assertEqual(columns_after_restart, columns)


if __name__ == "__main__":
    unittest.main()
