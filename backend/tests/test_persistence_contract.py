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


    def test_initialized_schema_columns_and_foreign_key_inventory_are_stable(self):
        expected_columns = {
            "auth_login_attempts": {"email", "attempts", "window_started_at", "locked_until"},
            "auth_sessions": {"token_hash", "user_id", "expires_at", "created_at"},
            "brain_session_calendar_audit": {"audit_id", "calendar_id", "event_type", "actor_user_id", "details_json", "created_at"},
            "brain_session_calendar_decisions": {"decision_id", "calendar_id", "actor_user_id", "actor_email", "decision", "rationale", "evidence_url", "created_at"},
            "brain_session_calendars": {"calendar_id", "provider", "symbol", "version", "status", "source_verified", "admin_reviewed", "submitted_by", "reviewed_by", "record_json", "created_at"},
            "copy_executions": {"copy_execution_id", "relationship_id", "source_trade_id", "copied_trade_id", "status", "failure_reason", "created_at", "updated_at", "lease_token", "lease_expires_at"},
            "copy_relationships": {"relationship_id", "source_account_id", "follower_account_id", "status", "created_at", "updated_at"},
            "paper_accounts": {"account_id", "owner_user_id", "starting_balance", "balance", "risk_profile", "created_at"},
            "participant_milestones": {"user_id", "joined_at", "first_trade_at"},
            "position_groups": {"group_id", "account_id", "symbol", "side", "status", "created_at", "closed_at"},
            "strategy_knowledge": {"strategy_id", "owner_user_id", "name", "category", "description", "entry_logic", "exit_logic", "risk_notes", "provenance", "evidence_status", "created_at", "updated_at"},
            "system_safety_state": {"singleton_id", "emergency_stop_active", "updated_at"},
            "trades": {"trade_id", "account_id", "client_order_id", "symbol", "side", "quantity", "entry_price", "stop_loss", "take_profit", "status", "risk_amount", "realized_pnl", "opened_at", "closed_at", "created_at", "position_group_id", "copied_from_trade_id", "copy_group_id", "gross_realized_pnl", "spread_cost", "commission_cost", "swap_cost", "other_costs"},
            "users": {"user_id", "email", "password_hash", "created_at"},
        }

        with database.get_connection() as connection:
            actual_columns = {
                table: {
                    row["name"]
                    for row in connection.execute(
                        f"PRAGMA table_xinfo('{table}')"
                    ).fetchall()
                    if row["hidden"] == 0
                }
                for table in expected_columns
            }
            foreign_key_count = sum(
                len(connection.execute(
                    f"PRAGMA foreign_key_list('{table}')"
                ).fetchall())
                for table in expected_columns
            )

        self.assertEqual(actual_columns, expected_columns)
        self.assertEqual(sum(map(len, actual_columns.values())), 107)
        self.assertEqual(foreign_key_count, 13)

    def test_initialized_schema_foreign_keys_and_named_index_columns_are_stable(self):
        expected_foreign_keys = {
            ("auth_sessions", "user_id", "users", "user_id", "CASCADE"),
            ("brain_session_calendar_audit", "calendar_id", "brain_session_calendars", "calendar_id", "NO ACTION"),
            ("brain_session_calendar_decisions", "calendar_id", "brain_session_calendars", "calendar_id", "NO ACTION"),
            ("copy_executions", "copied_trade_id", "trades", "trade_id", "NO ACTION"),
            ("copy_executions", "source_trade_id", "trades", "trade_id", "NO ACTION"),
            ("copy_executions", "relationship_id", "copy_relationships", "relationship_id", "NO ACTION"),
            ("copy_relationships", "follower_account_id", "paper_accounts", "account_id", "NO ACTION"),
            ("copy_relationships", "source_account_id", "paper_accounts", "account_id", "NO ACTION"),
            ("paper_accounts", "owner_user_id", "users", "user_id", "NO ACTION"),
            ("participant_milestones", "user_id", "users", "user_id", "CASCADE"),
            ("position_groups", "account_id", "paper_accounts", "account_id", "NO ACTION"),
            ("strategy_knowledge", "owner_user_id", "users", "user_id", "CASCADE"),
            ("trades", "account_id", "paper_accounts", "account_id", "NO ACTION"),
        }
        expected_named_indexes = {
            "idx_auth_sessions_user": ("user_id",),
            "idx_copy_relationships_source": ("source_account_id", "status"),
            "idx_copy_relationships_follower": ("follower_account_id", "status"),
            "idx_copy_executions_source_trade": ("source_trade_id",),
            "idx_copy_executions_copied_trade": ("copied_trade_id",),
            "idx_trades_account": ("account_id",),
            "idx_trades_status": ("status",),
            "idx_strategy_knowledge_owner": ("owner_user_id", "created_at"),
            "idx_strategy_knowledge_category": ("category", "evidence_status"),
            "idx_trades_position_group": ("position_group_id",),
            "idx_trades_copy_group": ("copy_group_id",),
            "idx_position_groups_account": ("account_id",),
        }

        with database.get_connection() as connection:
            actual_foreign_keys = set()
            for table in (
                "users", "participant_milestones", "auth_login_attempts",
                "auth_sessions", "paper_accounts", "trades", "position_groups",
                "copy_relationships", "copy_executions", "system_safety_state",
                "strategy_knowledge", "brain_session_calendars",
                "brain_session_calendar_decisions", "brain_session_calendar_audit",
            ):
                actual_foreign_keys.update(
                    (
                        table, row["from"], row["table"], row["to"],
                        row["on_delete"],
                    )
                    for row in connection.execute(
                        f"PRAGMA foreign_key_list('{table}')"
                    ).fetchall()
                )

            actual_named_indexes = {
                row["name"]: tuple(
                    column["name"]
                    for column in connection.execute(
                        f"PRAGMA index_info('{row['name']}')"
                    ).fetchall()
                )
                for row in connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }

        self.assertEqual(actual_foreign_keys, expected_foreign_keys)
        self.assertEqual(actual_named_indexes, expected_named_indexes)

    def test_calendar_registry_and_history_triggers_enforce_append_only_contract(self):
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO brain_session_calendars (
                    calendar_id, provider, symbol, version, status,
                    submitted_by, record_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("calendar-contract-1", "test-provider", "XAUUSD", 1,
                 "PENDING", "contract-user", '{"source":"original"}'),
            )
            connection.execute(
                """
                INSERT INTO brain_session_calendar_decisions (
                    decision_id, calendar_id, actor_user_id, actor_email,
                    decision, rationale, evidence_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("decision-contract-1", "calendar-contract-1",
                 "contract-admin", "admin@example.com", "VERIFY_SOURCE",
                 "contract test", "https://example.com/evidence"),
            )
            connection.execute(
                """
                INSERT INTO brain_session_calendar_audit (
                    audit_id, calendar_id, event_type, actor_user_id, details_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                ("audit-contract-1", "calendar-contract-1", "SUBMITTED",
                 "contract-user", '{"event":"submitted"}'),
            )

        forbidden_statements = (
            (
                "UPDATE brain_session_calendars SET record_json = ? "
                "WHERE calendar_id = ?",
                ('{"source":"changed"}', "calendar-contract-1"),
            ),
            (
                "DELETE FROM brain_session_calendars WHERE calendar_id = ?",
                ("calendar-contract-1",),
            ),
            (
                "UPDATE brain_session_calendar_decisions SET rationale = ? "
                "WHERE decision_id = ?",
                ("changed", "decision-contract-1"),
            ),
            (
                "DELETE FROM brain_session_calendar_decisions "
                "WHERE decision_id = ?",
                ("decision-contract-1",),
            ),
            (
                "UPDATE brain_session_calendar_audit SET details_json = ? "
                "WHERE audit_id = ?",
                ('{"event":"changed"}', "audit-contract-1"),
            ),
            (
                "DELETE FROM brain_session_calendar_audit WHERE audit_id = ?",
                ("audit-contract-1",),
            ),
        )

        for statement, parameters in forbidden_statements:
            with self.subTest(statement=statement.split()[0:3]):
                with self.assertRaises(database.sqlite3.IntegrityError):
                    with database.get_connection() as connection:
                        connection.execute(statement, parameters)

        with database.get_connection() as connection:
            calendar = connection.execute(
                "SELECT record_json FROM brain_session_calendars "
                "WHERE calendar_id = ?",
                ("calendar-contract-1",),
            ).fetchone()
            decision = connection.execute(
                "SELECT rationale FROM brain_session_calendar_decisions "
                "WHERE decision_id = ?",
                ("decision-contract-1",),
            ).fetchone()
            audit = connection.execute(
                "SELECT details_json FROM brain_session_calendar_audit "
                "WHERE audit_id = ?",
                ("audit-contract-1",),
            ).fetchone()

        self.assertEqual(calendar["record_json"], '{"source":"original"}')
        self.assertEqual(decision["rationale"], "contract test")
        self.assertEqual(audit["details_json"], '{"event":"submitted"}')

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
