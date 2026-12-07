"""Regression tests for startup data migrations that must preserve user history."""
import sqlite3
import unittest

from app.database import (
    migrate_account_risk_profiles,
    migrate_participant_milestones,
    migrate_copy_execution_leases,
    migrate_trade_columns,
    migrate_trade_cost_ledger,
    migrate_account_ownership,
    seed_strategy_knowledge,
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
        first_legacy_expiry = legacy["lease_expires_at"]
        self.assertEqual(claimed["lease_token"], "worker-token")
        self.assertEqual(claimed["lease_expires_at"], "2099-01-01T00:00:00Z")
        self.assertIsNone(failed["lease_expires_at"])

        # Re-running startup migration must preserve both the legacy expiry
        # timestamp and any active worker-owned lease.
        migrate_copy_execution_leases(self.connection)
        legacy_after_restart = self.connection.execute(
            "SELECT lease_expires_at FROM copy_executions "
            "WHERE execution_id = 'legacy-pending'"
        ).fetchone()
        self.assertEqual(legacy_after_restart["lease_expires_at"], first_legacy_expiry)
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

        # A second startup must safely recognize the columns already exist
        # without refreshing a previously assigned legacy expiry timestamp.
        preserved_expiry = "2000-01-01 00:00:00"
        self.connection.execute(
            "UPDATE copy_executions SET lease_expires_at = ? "
            "WHERE execution_id = 'legacy-pending'",
            (preserved_expiry,),
        )
        migrate_copy_execution_leases(self.connection)
        expiry_after_restart = self.connection.execute(
            "SELECT lease_expires_at FROM copy_executions "
            "WHERE execution_id = 'legacy-pending'"
        ).fetchone()
        self.assertEqual(expiry_after_restart["lease_expires_at"], preserved_expiry)
        columns_after_restart = {
            row["name"]
            for row in self.connection.execute(
                "PRAGMA table_info(copy_executions)"
            )
        }
        self.assertEqual(columns_after_restart, columns)


    def test_trade_migrations_add_columns_and_preserve_legacy_pnl(self):
        self.connection.execute(
            """
            CREATE TABLE trades (
                trade_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                realized_pnl REAL NOT NULL DEFAULT 0
            )
            """
        )
        self.connection.executemany(
            "INSERT INTO trades (trade_id, status, realized_pnl) VALUES (?, ?, ?)",
            [
                ("closed-profit", "CLOSED", 125.50),
                ("closed-loss", "CLOSED", -42.25),
                ("open-trade", "OPEN", 0),
            ],
        )

        migrate_trade_columns(self.connection)
        migrate_trade_cost_ledger(self.connection)

        columns = {
            row["name"]
            for row in self.connection.execute("PRAGMA table_info(trades)")
        }
        self.assertTrue({
            "position_group_id",
            "copied_from_trade_id",
            "copy_group_id",
            "gross_realized_pnl",
            "spread_cost",
            "commission_cost",
            "swap_cost",
            "other_costs",
        }.issubset(columns))

        rows = {
            row["trade_id"]: row
            for row in self.connection.execute(
                "SELECT * FROM trades"
            )
        }
        self.assertEqual(rows["closed-profit"]["realized_pnl"], 125.50)
        self.assertEqual(rows["closed-profit"]["gross_realized_pnl"], 125.50)
        self.assertEqual(rows["closed-loss"]["realized_pnl"], -42.25)
        self.assertEqual(rows["closed-loss"]["gross_realized_pnl"], -42.25)
        self.assertIsNone(rows["open-trade"]["gross_realized_pnl"])

        for trade_id in ("closed-profit", "closed-loss", "open-trade"):
            for cost_column in (
                "spread_cost",
                "commission_cost",
                "swap_cost",
                "other_costs",
            ):
                self.assertEqual(rows[trade_id][cost_column], 0)

        # Startup reruns must preserve existing values and avoid duplicate columns.
        migrate_trade_columns(self.connection)
        migrate_trade_cost_ledger(self.connection)
        repeated = self.connection.execute(
            "SELECT realized_pnl, gross_realized_pnl FROM trades "
            "WHERE trade_id = 'closed-profit'"
        ).fetchone()
        self.assertEqual(repeated["realized_pnl"], 125.50)
        self.assertEqual(repeated["gross_realized_pnl"], 125.50)
        columns_after_restart = {
            row["name"]
            for row in self.connection.execute("PRAGMA table_info(trades)")
        }
        self.assertEqual(columns_after_restart, columns)


    def test_trade_cost_ledger_preserves_existing_gross_pnl_and_costs(self):
        self.connection.execute(
            """
            CREATE TABLE trades (
                trade_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                realized_pnl REAL NOT NULL DEFAULT 0,
                gross_realized_pnl REAL,
                spread_cost REAL NOT NULL DEFAULT 0,
                commission_cost REAL NOT NULL DEFAULT 0,
                swap_cost REAL NOT NULL DEFAULT 0,
                other_costs REAL NOT NULL DEFAULT 0
            )
            """
        )
        expected = (180.0, 150.0, 2.5, 7.0, 1.5, 4.0)
        self.connection.execute(
            """
            INSERT INTO trades (
                trade_id, status, realized_pnl, gross_realized_pnl,
                spread_cost, commission_cost, swap_cost, other_costs
            ) VALUES (?, 'CLOSED', ?, ?, ?, ?, ?, ?)
            """,
            ("audited-trade", *expected),
        )

        migrate_trade_cost_ledger(self.connection)
        migrate_trade_cost_ledger(self.connection)

        row = self.connection.execute(
            """
            SELECT realized_pnl, gross_realized_pnl, spread_cost,
                   commission_cost, swap_cost, other_costs
            FROM trades WHERE trade_id = 'audited-trade'
            """
        ).fetchone()
        self.assertEqual(tuple(row), expected)


    def test_account_ownership_migration_preserves_legacy_accounts_unassigned(self):
        self.connection.executescript(
            """
            CREATE TABLE users (
                user_id TEXT PRIMARY KEY
            );
            CREATE TABLE paper_accounts (
                account_id TEXT PRIMARY KEY,
                starting_balance REAL NOT NULL,
                balance REAL NOT NULL
            );
            INSERT INTO users (user_id) VALUES ('known-user');
            INSERT INTO paper_accounts (account_id, starting_balance, balance)
            VALUES ('legacy-account', 10000, 9750);
            """
        )

        # Exercise the declared relationship with SQLite FK enforcement enabled.
        self.connection.execute("PRAGMA foreign_keys = ON")
        migrate_account_ownership(self.connection)

        columns = {
            row["name"]
            for row in self.connection.execute(
                "PRAGMA table_info(paper_accounts)"
            )
        }
        self.assertIn("owner_user_id", columns)
        ownership_foreign_keys = self.connection.execute(
            "PRAGMA foreign_key_list(paper_accounts)"
        ).fetchall()
        self.assertTrue(
            any(
                row["table"] == "users"
                and row["from"] == "owner_user_id"
                and row["to"] == "user_id"
                for row in ownership_foreign_keys
            ),
            "owner_user_id must retain its users(user_id) foreign-key relationship",
        )

        legacy = self.connection.execute(
            """
            SELECT account_id, starting_balance, balance, owner_user_id
            FROM paper_accounts WHERE account_id = 'legacy-account'
            """
        ).fetchone()
        self.assertEqual(legacy["account_id"], "legacy-account")
        self.assertEqual(legacy["starting_balance"], 10000)
        self.assertEqual(legacy["balance"], 9750)
        self.assertIsNone(legacy["owner_user_id"])

        # A nonexistent user must not be accepted as an account owner.
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE paper_accounts SET owner_user_id = 'missing-user' "
                "WHERE account_id = 'legacy-account'"
            )

        # An explicit later assignment must survive repeated startup migration.
        self.connection.execute(
            "UPDATE paper_accounts SET owner_user_id = 'known-user' "
            "WHERE account_id = 'legacy-account'"
        )
        migrate_account_ownership(self.connection)
        assigned = self.connection.execute(
            "SELECT owner_user_id FROM paper_accounts "
            "WHERE account_id = 'legacy-account'"
        ).fetchone()
        self.assertEqual(assigned["owner_user_id"], "known-user")
        columns_after_restart = {
            row["name"]
            for row in self.connection.execute(
                "PRAGMA table_info(paper_accounts)"
            )
        }
        self.assertEqual(columns_after_restart, columns)


    def test_milestone_backfill_keeps_joined_date_and_leaves_no_trade_unset(self):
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
            INSERT INTO users (user_id, created_at)
            VALUES ('user-existing', '2026-01-01T00:00:00Z'),
                   ('user-new', '2026-03-01T00:00:00Z');
            INSERT INTO participant_milestones (user_id, joined_at, first_trade_at)
            VALUES ('user-existing', '2025-12-15T00:00:00Z', NULL);
            INSERT INTO paper_accounts (account_id, owner_user_id)
            VALUES ('account-rejected-only', 'user-existing');
            INSERT INTO trades (trade_id, account_id, status, opened_at, created_at)
            VALUES ('rejected-only', 'account-rejected-only', 'REJECTED',
                    '2026-01-02T00:00:00Z', '2026-01-02T00:00:00Z');
            """
        )

        migrate_participant_milestones(self.connection)

        rows = {
            row["user_id"]: row
            for row in self.connection.execute(
                "SELECT user_id, joined_at, first_trade_at "
                "FROM participant_milestones"
            )
        }
        self.assertEqual(rows["user-existing"]["joined_at"], "2025-12-15T00:00:00Z")
        self.assertIsNone(rows["user-existing"]["first_trade_at"])
        self.assertEqual(rows["user-new"]["joined_at"], "2026-03-01T00:00:00Z")
        self.assertIsNone(rows["user-new"]["first_trade_at"])

        migrate_participant_milestones(self.connection)
        repeated = self.connection.execute(
            "SELECT COUNT(*) FROM participant_milestones"
        ).fetchone()[0]
        self.assertEqual(repeated, 2)


    def test_risk_profile_migration_adds_legacy_column_and_handles_thresholds(self):
        self.connection.execute(
            """
            CREATE TABLE paper_accounts (
                account_id TEXT PRIMARY KEY,
                starting_balance REAL NOT NULL,
                balance REAL NOT NULL
            )
            """
        )
        self.connection.executemany(
            """
            INSERT INTO paper_accounts (account_id, starting_balance, balance)
            VALUES (?, ?, ?)
            """,
            [
                ("below-starter-limit", 4999.99, 4999.99),
                ("at-starter-limit", 5000, 5000),
                ("below-premium-limit", 24999.99, 24999.99),
                ("at-premium-limit", 25000, 25000),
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
        self.assertEqual(
            rows,
            {
                "below-starter-limit": "STARTER",
                "at-starter-limit": "STANDARD",
                "below-premium-limit": "STANDARD",
                "at-premium-limit": "PREMIUM",
            },
        )
        columns = {
            row["name"]
            for row in self.connection.execute(
                "PRAGMA table_info(paper_accounts)"
            )
        }
        self.assertIn("risk_profile", columns)
        self.assertEqual(
            sum(1 for name in columns if name == "risk_profile"),
            1,
        )


    def test_full_startup_upgrade_preserves_legacy_participant_and_trade_history(self):
        """Upgrade a pre-ownership/pre-cost/pre-lease DB through the real init_db path."""
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from app import database

        with tempfile.TemporaryDirectory() as directory:
            legacy_path = Path(directory) / "legacy-taimobot.db"
            legacy = sqlite3.connect(legacy_path)
            legacy.executescript(
                """
                CREATE TABLE users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE paper_accounts (
                    account_id TEXT PRIMARY KEY,
                    starting_balance REAL NOT NULL CHECK (starting_balance > 0),
                    balance REAL NOT NULL CHECK (balance >= 0),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE trades (
                    trade_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    client_order_id TEXT NOT NULL UNIQUE,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
                    quantity REAL NOT NULL CHECK (quantity > 0),
                    entry_price REAL NOT NULL CHECK (entry_price > 0),
                    stop_loss REAL NOT NULL CHECK (stop_loss > 0),
                    take_profit REAL,
                    status TEXT NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN ('PENDING', 'OPEN', 'CLOSED', 'REJECTED')),
                    risk_amount REAL NOT NULL CHECK (risk_amount >= 0),
                    realized_pnl REAL NOT NULL DEFAULT 0,
                    opened_at TEXT,
                    closed_at TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (account_id) REFERENCES paper_accounts(account_id)
                );
                CREATE TABLE copy_relationships (
                    relationship_id TEXT PRIMARY KEY,
                    source_account_id TEXT NOT NULL,
                    follower_account_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (source_account_id, follower_account_id)
                );
                CREATE TABLE copy_executions (
                    copy_execution_id TEXT PRIMARY KEY,
                    relationship_id TEXT NOT NULL,
                    source_trade_id TEXT NOT NULL,
                    copied_trade_id TEXT,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    failure_reason TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                INSERT INTO users (user_id, email, password_hash, created_at)
                VALUES ('legacy-user', 'legacy@example.test', 'existing-hash',
                        '2025-10-01T09:00:00Z');
                INSERT INTO paper_accounts (account_id, starting_balance, balance, created_at)
                VALUES ('legacy-account', 10000, 9875.5, '2025-10-02T09:00:00Z');
                INSERT INTO trades (
                    trade_id, account_id, client_order_id, symbol, side, quantity,
                    entry_price, stop_loss, take_profit, status, risk_amount,
                    realized_pnl, opened_at, closed_at, created_at
                ) VALUES (
                    'legacy-trade', 'legacy-account', 'legacy-order', 'XAUUSD',
                    'BUY', 0.1, 2000, 1990, 2020, 'CLOSED', 100,
                    125.5, '2025-10-03T09:00:00Z', '2025-10-03T10:00:00Z',
                    '2025-10-03T09:00:00Z'
                );
                """
            )
            legacy.commit()
            legacy.close()

            with patch.object(database, "DB_PATH", legacy_path):
                database.init_db()
                # A second startup must be safe and must not rewrite history.
                database.init_db()

            upgraded = sqlite3.connect(legacy_path)
            upgraded.row_factory = sqlite3.Row
            try:
                user = upgraded.execute(
                    "SELECT user_id, email, password_hash, created_at FROM users"
                ).fetchone()
                account = upgraded.execute(
                    "SELECT account_id, starting_balance, balance, owner_user_id, "
                    "risk_profile FROM paper_accounts WHERE account_id = 'legacy-account'"
                ).fetchone()
                trade = upgraded.execute(
                    "SELECT trade_id, realized_pnl, gross_realized_pnl, "
                    "spread_cost, commission_cost, swap_cost, other_costs "
                    "FROM trades WHERE trade_id = 'legacy-trade'"
                ).fetchone()
                milestone = upgraded.execute(
                    "SELECT joined_at, first_trade_at FROM participant_milestones "
                    "WHERE user_id = 'legacy-user'"
                ).fetchone()

                self.assertEqual(tuple(user), (
                    "legacy-user", "legacy@example.test", "existing-hash",
                    "2025-10-01T09:00:00Z",
                ))
                self.assertEqual(account["account_id"], "legacy-account")
                self.assertEqual(account["starting_balance"], 10000)
                self.assertEqual(account["balance"], 9875.5)
                # Legacy ownership stays unassigned; no participant is silently claimed.
                self.assertIsNone(account["owner_user_id"])
                self.assertEqual(account["risk_profile"], "STANDARD")
                self.assertEqual(trade["trade_id"], "legacy-trade")
                self.assertEqual(trade["realized_pnl"], 125.5)
                self.assertEqual(trade["gross_realized_pnl"], 125.5)
                for field in ("spread_cost", "commission_cost", "swap_cost", "other_costs"):
                    self.assertEqual(trade[field], 0)
                self.assertEqual(milestone["joined_at"], "2025-10-01T09:00:00Z")
                # Without a trustworthy legacy owner link, first-trade history
                # is deliberately not attributed to this user.
                self.assertIsNone(milestone["first_trade_at"])

                lease_columns = {
                    row["name"] for row in upgraded.execute(
                        "PRAGMA table_info(copy_executions)"
                    )
                }
                self.assertTrue({"lease_token", "lease_expires_at"}.issubset(lease_columns))
            finally:
                upgraded.close()



    def test_builtin_strategy_seed_is_idempotent_and_never_overwrites_existing_records(self):
        self.connection.execute(
            """
            CREATE TABLE strategy_knowledge (
                strategy_id TEXT PRIMARY KEY,
                owner_user_id TEXT,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL,
                entry_logic TEXT NOT NULL,
                exit_logic TEXT NOT NULL,
                risk_notes TEXT NOT NULL,
                provenance TEXT NOT NULL DEFAULT 'USER_SUBMITTED',
                evidence_status TEXT NOT NULL DEFAULT 'UNVALIDATED'
            )
            """
        )
        # A user-created record may already occupy a built-in identifier.
        # The startup seed must not rewrite or promote that existing record.
        self.connection.execute(
            """
            INSERT INTO strategy_knowledge (
                strategy_id, owner_user_id, name, category, description,
                entry_logic, exit_logic, risk_notes, provenance, evidence_status
            ) VALUES (
                'builtin-scalping', 'user-1', 'My reviewed scalping method',
                'CUSTOM', 'User-authored description', 'User entry rule',
                'User exit rule', 'User risk note', 'USER_SUBMITTED', 'PAPER_TESTED'
            )
            """
        )

        seed_strategy_knowledge(self.connection)
        seed_strategy_knowledge(self.connection)

        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM strategy_knowledge"
            ).fetchone()[0],
            12,
        )
        existing = self.connection.execute(
            """
            SELECT owner_user_id, name, category, description, entry_logic,
                   exit_logic, risk_notes, provenance, evidence_status
            FROM strategy_knowledge WHERE strategy_id = 'builtin-scalping'
            """
        ).fetchone()
        self.assertEqual(tuple(existing), (
            "user-1", "My reviewed scalping method", "CUSTOM",
            "User-authored description", "User entry rule", "User exit rule",
            "User risk note", "USER_SUBMITTED", "PAPER_TESTED",
        ))

        builtins = self.connection.execute(
            """
            SELECT COUNT(*) FROM strategy_knowledge
            WHERE provenance = 'BUILTIN_REFERENCE'
              AND evidence_status = 'UNVALIDATED'
            """
        ).fetchone()[0]
        self.assertEqual(builtins, 11)



    def test_full_startup_never_resets_existing_emergency_stop_state(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from app import database

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "safety-state.db"
            initial = sqlite3.connect(db_path)
            initial.execute(
                """
                CREATE TABLE system_safety_state (
                    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                    emergency_stop_active INTEGER NOT NULL DEFAULT 0
                        CHECK (emergency_stop_active IN (0, 1)),
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            initial.execute(
                """
                INSERT INTO system_safety_state (
                    singleton_id, emergency_stop_active, updated_at
                ) VALUES (1, 1, '2026-12-01T12:00:00Z')
                """
            )
            initial.commit()
            initial.close()

            with patch.object(database, "DB_PATH", db_path):
                database.init_db()
                database.init_db()

            upgraded = sqlite3.connect(db_path)
            try:
                state = upgraded.execute(
                    """
                    SELECT singleton_id, emergency_stop_active, updated_at
                    FROM system_safety_state
                    """
                ).fetchone()
                self.assertEqual(
                    state,
                    (1, 1, "2026-12-01T12:00:00Z"),
                )
            finally:
                upgraded.close()


if __name__ == "__main__":
    unittest.main()
