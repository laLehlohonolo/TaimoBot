
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from app import database
from app.copy_trading import (
    close_trade_with_copies, close_position_group_with_copies,
    replicate_open_trade
)
from app.execution import (
    open_paper_trade, create_position_group, update_copy_relationship_status
)
from app.safety import deactivate_emergency_stop


class CopyTradingDatabaseTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "test_taimobot.db"
        database.init_db()
        deactivate_emergency_stop()
        # These tests verify copy-trading behavior, not the wall-clock
        # maintenance gate. The dedicated maintenance tests cover that gate.
        self.maintenance_window_patch = patch(
            "app.safety.is_maintenance_window", return_value=False
        )
        self.maintenance_window_patch.start()

        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO paper_accounts
                    (account_id, starting_balance, balance, risk_profile)
                VALUES
                    ('SOURCE-001', 10000, 10000, 'STANDARD'),
                    ('FOLLOWER-001', 5000, 5000, 'STANDARD')
                """
            )

    def tearDown(self):
        self.maintenance_window_patch.stop()
        deactivate_emergency_stop()
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_copy_tables_are_created(self):
        with database.get_connection() as connection:
            tables = {
                row["name"]
                for row in connection.execute(
                    """
                    SELECT name
                    FROM sqlite_master
                    WHERE type = 'table'
                    """
                ).fetchall()
            }

        self.assertIn("copy_relationships", tables)
        self.assertIn("copy_executions", tables)

    def test_create_copy_relationship(self):
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO copy_relationships (
                    relationship_id,
                    source_account_id,
                    follower_account_id
                )
                VALUES ('REL-001', 'SOURCE-001', 'FOLLOWER-001')
                """
            )

            relationship = connection.execute(
                """
                SELECT *
                FROM copy_relationships
                WHERE relationship_id = 'REL-001'
                """
            ).fetchone()

        self.assertIsNotNone(relationship)
        self.assertEqual(relationship["status"], "ACTIVE")

    def test_self_follow_is_rejected(self):
        with database.get_connection() as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO copy_relationships (
                        relationship_id,
                        source_account_id,
                        follower_account_id
                    )
                    VALUES ('REL-SELF', 'SOURCE-001', 'SOURCE-001')
                    """
                )

    def test_duplicate_relationship_is_rejected(self):
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO copy_relationships (
                    relationship_id,
                    source_account_id,
                    follower_account_id
                )
                VALUES ('REL-001', 'SOURCE-001', 'FOLLOWER-001')
                """
            )

            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO copy_relationships (
                        relationship_id,
                        source_account_id,
                        follower_account_id
                    )
                    VALUES ('REL-002', 'SOURCE-001', 'FOLLOWER-001')
                    """
                )

    def test_invalid_relationship_status_is_rejected(self):
        with database.get_connection() as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO copy_relationships (
                        relationship_id,
                        source_account_id,
                        follower_account_id,
                        status
                    )
                    VALUES (
                        'REL-INVALID',
                        'SOURCE-001',
                        'FOLLOWER-001',
                        'INVALID'
                    )
                    """
                )

    def test_relationship_requires_existing_accounts(self):
        with database.get_connection() as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO copy_relationships (
                        relationship_id,
                        source_account_id,
                        follower_account_id
                    )
                    VALUES (
                        'REL-UNKNOWN',
                        'UNKNOWN-SOURCE',
                        'FOLLOWER-001'
                    )
                    """
                )

    def test_copy_execution_requires_unique_source_trade_per_relationship(self):
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO copy_relationships (
                    relationship_id,
                    source_account_id,
                    follower_account_id
                )
                VALUES ('REL-001', 'SOURCE-001', 'FOLLOWER-001')
                """
            )

            connection.execute(
                """
                INSERT INTO trades (
                    trade_id,
                    account_id,
                    client_order_id,
                    symbol,
                    side,
                    quantity,
                    entry_price,
                    stop_loss,
                    status,
                    risk_amount
                )
                VALUES (
                    'TRADE-001',
                    'SOURCE-001',
                    'ORDER-001',
                    'EURUSD',
                    'BUY',
                    0.1,
                    1.1,
                    1.09,
                    'OPEN',
                    10
                )
                """
            )

            connection.execute(
                """
                INSERT INTO copy_executions (
                    copy_execution_id,
                    relationship_id,
                    source_trade_id,
                    status
                )
                VALUES (
                    'COPY-001',
                    'REL-001',
                    'TRADE-001',
                    'PENDING'
                )
                """
            )

            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO copy_executions (
                        copy_execution_id,
                        relationship_id,
                        source_trade_id,
                        status
                    )
                    VALUES (
                        'COPY-002',
                        'REL-001',
                        'TRADE-001',
                        'PENDING'
                    )
                    """
                )

    def test_invalid_copy_execution_status_is_rejected(self):
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO copy_relationships (
                    relationship_id,
                    source_account_id,
                    follower_account_id
                )
                VALUES ('REL-001', 'SOURCE-001', 'FOLLOWER-001')
                """
            )

            connection.execute(
                """
                INSERT INTO trades (
                    trade_id,
                    account_id,
                    client_order_id,
                    symbol,
                    side,
                    quantity,
                    entry_price,
                    stop_loss,
                    status,
                    risk_amount
                )
                VALUES (
                    'TRADE-001',
                    'SOURCE-001',
                    'ORDER-001',
                    'EURUSD',
                    'BUY',
                    0.1,
                    1.1,
                    1.09,
                    'OPEN',
                    10
                )
                """
            )

            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO copy_executions (
                        copy_execution_id,
                        relationship_id,
                        source_trade_id,
                        status
                    )
                    VALUES (
                        'COPY-INVALID',
                        'REL-001',
                        'TRADE-001',
                        'INVALID'
                    )
                    """
                )


    def create_relationship(self, relationship_id="REL-001"):
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO copy_relationships (
                    relationship_id,
                    source_account_id,
                    follower_account_id
                )
                VALUES (?, 'SOURCE-001', 'FOLLOWER-001')
                """,
                (relationship_id,)
            )
        return relationship_id

    def open_trade(self, account_id, order_id):
        return open_paper_trade(
            account_id=account_id,
            client_order_id=order_id,
            side="BUY",
            entry_price=4000,
            stop_loss=3990,
            symbol="XAUUSD"
        )

    def test_repeated_copy_attempt_does_not_create_duplicate_trade(self):
        self.create_relationship()
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-001")

        first = replicate_open_trade(source["trade_id"])
        second = replicate_open_trade(source["trade_id"])

        self.assertEqual(first["successful_copies"], 1)
        self.assertEqual(second["successful_copies"], 0)
        self.assertEqual(second["copies"][0]["status"], "DUPLICATE")
        self.assertTrue(second["copies"][0]["duplicate_prevented"])

        with database.get_connection() as connection:
            copies = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM trades
                WHERE account_id = 'FOLLOWER-001'
                  AND copied_from_trade_id = ?
                """,
                (source["trade_id"],)
            ).fetchone()["total"]
            executions = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM copy_executions
                WHERE source_trade_id = ?
                """,
                (source["trade_id"],)
            ).fetchone()["total"]

        self.assertEqual(copies, 1)
        self.assertEqual(executions, 1)

    def test_expired_copy_lease_recovers_committed_follower_trade_without_duplicate(self):
        relationship_id = self.create_relationship("REL-RECOVER-COMMITTED")
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-RECOVER")
        copy_order_id = f"COPY-{relationship_id}-{source['trade_id']}"

        # Simulate a worker that committed the follower trade but stopped
        # before it could finalize the corresponding copy-execution record.
        follower_trade = open_paper_trade(
            account_id="FOLLOWER-001",
            client_order_id=copy_order_id,
            side="BUY",
            entry_price=4000,
            stop_loss=3990,
            symbol="XAUUSD"
        )

        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO copy_executions (
                    copy_execution_id, relationship_id, source_trade_id,
                    status, lease_token, lease_expires_at
                )
                VALUES (
                    'COPY-RECOVERY-COMMITTED', ?, ?, 'PENDING',
                    'interrupted-worker-token', datetime('now', '-1 minute')
                )
                """,
                (relationship_id, source["trade_id"])
            )

        recovered = replicate_open_trade(source["trade_id"])
        self.assertEqual(recovered["successful_copies"], 1)
        self.assertEqual(recovered["copies"][0]["status"], "COPIED")
        self.assertTrue(recovered["copies"][0]["duplicate_prevented"])
        self.assertEqual(recovered["copies"][0]["copied_trade_id"], follower_trade["trade_id"])

        with database.get_connection() as connection:
            execution = connection.execute(
                """
                SELECT status, copied_trade_id, lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone()
            copies = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM trades
                WHERE account_id = 'FOLLOWER-001'
                  AND client_order_id = ?
                """,
                (copy_order_id,)
            ).fetchone()["total"]

        self.assertEqual(execution["status"], "COPIED")
        self.assertEqual(execution["copied_trade_id"], follower_trade["trade_id"])
        self.assertIsNone(execution["lease_token"])
        self.assertIsNone(execution["lease_expires_at"])
        self.assertEqual(copies, 1)

    def test_closing_follower_copy_alone_keeps_source_open_and_closes_execution(self):
        self.create_relationship("REL-FOLLOWER-ONLY-CLOSE")
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-FOLLOWER-ONLY")
        copied = replicate_open_trade(source["trade_id"])
        self.assertEqual(copied["successful_copies"], 1)
        copied_trade_id = copied["copies"][0]["copied_trade_id"]

        result = close_trade_with_copies(copied_trade_id, 4010)
        self.assertEqual(result["status"], "CLOSED")
        self.assertEqual(result["close_scope"], "FOLLOWER_ONLY")
        self.assertEqual(result["closed_copies"], 0)

        with database.get_connection() as connection:
            source_status = connection.execute(
                "SELECT status FROM trades WHERE trade_id = ?",
                (source["trade_id"],)
            ).fetchone()["status"]
            follower_status = connection.execute(
                "SELECT status FROM trades WHERE trade_id = ?",
                (copied_trade_id,)
            ).fetchone()["status"]
            execution_status = connection.execute(
                """
                SELECT status
                FROM copy_executions
                WHERE source_trade_id = ?
                """,
                (source["trade_id"],)
            ).fetchone()["status"]

        self.assertEqual(source_status, "OPEN")
        self.assertEqual(follower_status, "CLOSED")
        self.assertEqual(execution_status, "CLOSED")

    # Closed-source recovery must reconcile records, never reopen positions.
    def test_closed_source_recovers_pending_execution_for_already_closed_follower(self):
        relationship_id = self.create_relationship("REL-CLOSED-SOURCE-RECOVERY")
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-CLOSED-RECOVERY")
        copied = replicate_open_trade(source["trade_id"])
        self.assertEqual(copied["successful_copies"], 1)
        copied_trade_id = copied["copies"][0]["copied_trade_id"]

        close_trade_with_copies(source["trade_id"], 4010)

        # Simulate interruption after both positions closed but before the
        # copy-execution row was finalized.
        with database.get_connection() as connection:
            connection.execute(
                """
                UPDATE copy_executions
                SET status = 'PENDING',
                    copied_trade_id = NULL,
                    lease_token = 'interrupted-close-worker',
                    lease_expires_at = datetime('now', '-1 minute')
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            )

        with self.assertRaisesRegex(ValueError, "Only open source trades"):
            replicate_open_trade(source["trade_id"])

        with database.get_connection() as connection:
            execution = connection.execute(
                """
                SELECT status, copied_trade_id, lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone()
            follower_status = connection.execute(
                "SELECT status FROM trades WHERE trade_id = ?",
                (copied_trade_id,)
            ).fetchone()["status"]

        self.assertEqual(execution["status"], "CLOSED")
        self.assertEqual(execution["copied_trade_id"], copied_trade_id)
        self.assertIsNone(execution["lease_token"])
        self.assertIsNone(execution["lease_expires_at"])
        self.assertEqual(follower_status, "CLOSED")

    def test_closed_source_does_not_adopt_open_follower_during_recovery(self):
        relationship_id = self.create_relationship("REL-OPEN-FOLLOWER-RECOVERY")
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-OPEN-FOLLOWER")
        copy_order_id = f"COPY-{relationship_id}-{source['trade_id']}"
        follower = open_paper_trade(
            account_id="FOLLOWER-001",
            client_order_id=copy_order_id,
            side="BUY",
            entry_price=4000,
            stop_loss=3990,
            symbol="XAUUSD"
        )

        close_trade_with_copies(source["trade_id"], 4010)

        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO copy_executions (
                    copy_execution_id, relationship_id, source_trade_id,
                    status, lease_token, lease_expires_at
                )
                VALUES (
                    'COPY-CLOSED-SOURCE-OPEN-FOLLOWER', ?, ?, 'PENDING',
                    'interrupted-worker-token', datetime('now', '-1 minute')
                )
                """,
                (relationship_id, source["trade_id"])
            )

        with self.assertRaisesRegex(ValueError, "Only open source trades"):
            replicate_open_trade(source["trade_id"])

        with database.get_connection() as connection:
            execution = connection.execute(
                """
                SELECT status, failure_reason, lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone()
            follower_status = connection.execute(
                "SELECT status FROM trades WHERE trade_id = ?",
                (follower["trade_id"],)
            ).fetchone()["status"]

        self.assertEqual(execution["status"], "FAILED")
        self.assertIn("manual reconciliation required", execution["failure_reason"])
        self.assertIsNone(execution["lease_token"])
        self.assertIsNone(execution["lease_expires_at"])
        self.assertEqual(follower_status, "OPEN")

    def test_follower_risk_is_checked_independently(self):
        self.create_relationship()
        self.open_trade("FOLLOWER-001", "FOLLOWER-ORDER-001")
        self.open_trade("FOLLOWER-001", "FOLLOWER-ORDER-002")
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-RISK")

        result = replicate_open_trade(source["trade_id"])

        self.assertEqual(result["successful_copies"], 0)
        self.assertEqual(result["failed_copies"], 1)
        self.assertEqual(result["copies"][0]["status"], "FAILED")
        self.assertIn("combined open risk", result["copies"][0]["failure_reason"])

        with database.get_connection() as connection:
            follower_copies = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM trades
                WHERE account_id = 'FOLLOWER-001'
                  AND copied_from_trade_id = ?
                """,
                (source["trade_id"],)
            ).fetchone()["total"]

        self.assertEqual(follower_copies, 0)

    def test_pause_resume_and_stop_control_new_copies(self):
        relationship_id = self.create_relationship()
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-STATUS")

        paused = update_copy_relationship_status(relationship_id, "PAUSED")
        self.assertEqual(paused["status"], "PAUSED")

        paused_result = replicate_open_trade(source["trade_id"])
        self.assertEqual(paused_result["eligible_followers"], 0)
        self.assertEqual(paused_result["successful_copies"], 0)

        resumed = update_copy_relationship_status(relationship_id, "ACTIVE")
        self.assertEqual(resumed["status"], "ACTIVE")

        resumed_result = replicate_open_trade(source["trade_id"])
        self.assertEqual(resumed_result["successful_copies"], 1)

        stopped = update_copy_relationship_status(relationship_id, "STOPPED")
        self.assertEqual(stopped["status"], "STOPPED")

        with self.assertRaises(ValueError):
            update_copy_relationship_status(relationship_id, "ACTIVE")

    def test_closing_source_fails_uncommitted_pending_copy_and_releases_lease(self):
        relationship_id = self.create_relationship("REL-PENDING-CLOSE")
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-PENDING-CLOSE")

        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO copy_executions (
                    copy_execution_id, relationship_id, source_trade_id,
                    status, lease_token, lease_expires_at
                )
                VALUES (
                    'COPY-PENDING-CLOSE', ?, ?, 'PENDING',
                    'stale-worker-token', datetime('now', '+5 minutes')
                )
                """,
                (relationship_id, source["trade_id"])
            )

        result = close_trade_with_copies(source["trade_id"], 4010)
        self.assertEqual(result["status"], "CLOSED")

        with database.get_connection() as connection:
            execution = connection.execute(
                """
                SELECT status, failure_reason, lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ?
                  AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone()

        self.assertEqual(execution["status"], "FAILED")
        self.assertIn("Source trade closed", execution["failure_reason"])
        self.assertIsNone(execution["lease_token"])
        self.assertIsNone(execution["lease_expires_at"])

    def test_closing_source_updates_copy_execution_status(self):
        self.create_relationship()
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-CLOSE")
        copied = replicate_open_trade(source["trade_id"])
        self.assertEqual(copied["successful_copies"], 1)

        result = close_trade_with_copies(source["trade_id"], 4010)
        self.assertEqual(result["status"], "CLOSED")
        self.assertEqual(result["closed_copies"], 1)

        with database.get_connection() as connection:
            execution = connection.execute(
                """
                SELECT status
                FROM copy_executions
                WHERE source_trade_id = ?
                """,
                (source["trade_id"],)
            ).fetchone()
            copied_trade = connection.execute(
                """
                SELECT status
                FROM trades
                WHERE trade_id = ?
                """,
                (copied["copies"][0]["copied_trade_id"],)
            ).fetchone()

        self.assertEqual(execution["status"], "CLOSED")
        self.assertEqual(copied_trade["status"], "CLOSED")


    def test_source_close_persists_costs_without_duplicating_them_to_copy(self):
        self.create_relationship()
        source = self.open_trade("SOURCE-001", "SOURCE-COST-ORDER")
        copied = replicate_open_trade(source["trade_id"])
        self.assertEqual(copied["successful_copies"], 1)

        result = close_trade_with_copies(
            source["trade_id"],
            4010,
            spread_cost=0.10,
            commission_cost=0.20,
            swap_cost=0.05,
            other_costs=0.01,
        )
        self.assertEqual(result["status"], "CLOSED")

        with database.get_connection() as connection:
            rows = connection.execute(
                """
                SELECT trade_id, account_id, realized_pnl,
                       gross_realized_pnl, spread_cost,
                       commission_cost, swap_cost, other_costs
                FROM trades
                WHERE trade_id IN (?, ?)
                ORDER BY account_id
                """,
                (source["trade_id"], copied["copies"][0]["copied_trade_id"])
            ).fetchall()
            balances = {
                row["account_id"]: row["balance"]
                for row in connection.execute(
                    "SELECT account_id, balance FROM paper_accounts"
                ).fetchall()
            }

        source_row = next(row for row in rows if row["account_id"] == "SOURCE-001")
        copy_row = next(row for row in rows if row["account_id"] == "FOLLOWER-001")
        self.assertAlmostEqual(
            source_row["realized_pnl"],
            source_row["gross_realized_pnl"] - 0.36
        )
        self.assertAlmostEqual(source_row["spread_cost"], 0.10)
        self.assertAlmostEqual(source_row["commission_cost"], 0.20)
        self.assertAlmostEqual(source_row["swap_cost"], 0.05)
        self.assertAlmostEqual(source_row["other_costs"], 0.01)
        self.assertEqual(copy_row["realized_pnl"], copy_row["gross_realized_pnl"])
        self.assertEqual(copy_row["spread_cost"], 0)
        self.assertEqual(copy_row["commission_cost"], 0)
        self.assertEqual(copy_row["swap_cost"], 0)
        self.assertEqual(copy_row["other_costs"], 0)
        self.assertAlmostEqual(
            balances["SOURCE-001"],
            10000 + source_row["realized_pnl"]
        )
        self.assertAlmostEqual(
            balances["FOLLOWER-001"],
            5000 + copy_row["realized_pnl"]
        )


    def test_group_close_allocates_costs_by_quantity_and_not_to_copies(self):
        self.create_relationship("REL-GROUP-COSTS")
        group = create_position_group("SOURCE-001", "XAUUSD", "BUY")
        first = open_paper_trade(
            account_id="SOURCE-001",
            client_order_id="GROUP-COST-ORDER-1",
            side="BUY",
            entry_price=4000,
            stop_loss=3990,
            symbol="XAUUSD",
            position_group_id=group["group_id"],
        )
        second = open_paper_trade(
            account_id="SOURCE-001",
            client_order_id="GROUP-COST-ORDER-2",
            side="BUY",
            entry_price=4000,
            stop_loss=3980,
            symbol="XAUUSD",
            position_group_id=group["group_id"],
        )
        first_copy = replicate_open_trade(first["trade_id"])
        second_copy = replicate_open_trade(second["trade_id"])
        self.assertEqual(first_copy["successful_copies"], 1)
        self.assertEqual(second_copy["successful_copies"], 1)

        close_position_group_with_copies(
            group["group_id"],
            4010,
            spread_cost=0.30,
            commission_cost=0.06,
            swap_cost=0.03,
            other_costs=0.01,
        )

        with database.get_connection() as connection:
            rows = connection.execute(
                """
                SELECT trade_id, account_id, copied_from_trade_id,
                       quantity, gross_realized_pnl, realized_pnl,
                       spread_cost, commission_cost, swap_cost, other_costs
                FROM trades
                WHERE trade_id IN (?, ?, ?, ?)
                """,
                (
                    first["trade_id"],
                    second["trade_id"],
                    first_copy["copies"][0]["copied_trade_id"],
                    second_copy["copies"][0]["copied_trade_id"],
                )
            ).fetchall()
            balances = {
                row["account_id"]: row["balance"]
                for row in connection.execute(
                    "SELECT account_id, balance FROM paper_accounts"
                ).fetchall()
            }

        source_rows = [row for row in rows if row["copied_from_trade_id"] is None]
        copy_rows = [row for row in rows if row["copied_from_trade_id"] is not None]
        self.assertEqual(len(source_rows), 2)
        self.assertEqual(len(copy_rows), 2)

        total_quantity = sum(row["quantity"] for row in source_rows)
        self.assertAlmostEqual(sum(row["spread_cost"] for row in source_rows), 0.30)
        self.assertAlmostEqual(sum(row["commission_cost"] for row in source_rows), 0.06)
        self.assertAlmostEqual(sum(row["swap_cost"] for row in source_rows), 0.03)
        self.assertAlmostEqual(sum(row["other_costs"] for row in source_rows), 0.01)

        for row in source_rows:
            expected_spread = 0.30 * row["quantity"] / total_quantity
            self.assertAlmostEqual(row["spread_cost"], expected_spread)
            self.assertAlmostEqual(
                row["realized_pnl"],
                row["gross_realized_pnl"]
                - row["spread_cost"]
                - row["commission_cost"]
                - row["swap_cost"]
                - row["other_costs"],
            )

        for row in copy_rows:
            self.assertEqual(row["realized_pnl"], row["gross_realized_pnl"])
            self.assertEqual(row["spread_cost"], 0)
            self.assertEqual(row["commission_cost"], 0)
            self.assertEqual(row["swap_cost"], 0)
            self.assertEqual(row["other_costs"], 0)

        source_net = sum(row["realized_pnl"] for row in source_rows)
        copy_net = sum(row["realized_pnl"] for row in copy_rows)
        self.assertAlmostEqual(balances["SOURCE-001"], 10000 + source_net)
        self.assertAlmostEqual(balances["FOLLOWER-001"], 5000 + copy_net)


    def test_group_close_rolls_back_all_trades_balances_and_copy_records_on_midflight_failure(self):
        self.create_relationship("REL-GROUP-ROLLBACK")
        group = create_position_group("SOURCE-001", "XAUUSD", "BUY")
        first = open_paper_trade(
            account_id="SOURCE-001",
            client_order_id="GROUP-ROLLBACK-ORDER-1",
            side="BUY",
            entry_price=4000,
            stop_loss=3990,
            symbol="XAUUSD",
            position_group_id=group["group_id"],
        )
        second = open_paper_trade(
            account_id="SOURCE-001",
            client_order_id="GROUP-ROLLBACK-ORDER-2",
            side="BUY",
            entry_price=4000,
            stop_loss=3980,
            symbol="XAUUSD",
            position_group_id=group["group_id"],
        )
        first_copy = replicate_open_trade(first["trade_id"])
        second_copy = replicate_open_trade(second["trade_id"])
        self.assertEqual(first_copy["successful_copies"], 1)
        self.assertEqual(second_copy["successful_copies"], 1)

        with database.get_connection() as connection:
            before_balances = {
                row["account_id"]: row["balance"]
                for row in connection.execute(
                    "SELECT account_id, balance FROM paper_accounts"
                ).fetchall()
            }
            before_executions = [
                tuple(row) for row in connection.execute(
                    """
                    SELECT source_trade_id, status, lease_token, lease_expires_at
                    FROM copy_executions
                    WHERE source_trade_id IN (?, ?)
                    ORDER BY source_trade_id
                    """,
                    (first["trade_id"], second["trade_id"])
                ).fetchall()
            ]
            connection.execute(
                f"""
                CREATE TRIGGER fail_second_group_trade_close
                BEFORE UPDATE OF status ON trades
                WHEN OLD.trade_id = '{second["trade_id"]}'
                  AND NEW.status = 'CLOSED'
                BEGIN
                    SELECT RAISE(ABORT, 'injected mid-flight close failure');
                END
                """
            )

        with self.assertRaises(sqlite3.IntegrityError):
            close_position_group_with_copies(
                group["group_id"],
                4010,
                spread_cost=0.30,
                commission_cost=0.06,
            )

        with database.get_connection() as connection:
            trade_states = [
                tuple(row) for row in connection.execute(
                    """
                    SELECT trade_id, status, realized_pnl, gross_realized_pnl,
                           spread_cost, commission_cost
                    FROM trades
                    WHERE trade_id IN (?, ?, ?, ?)
                    ORDER BY trade_id
                    """,
                    (
                        first["trade_id"],
                        second["trade_id"],
                        first_copy["copies"][0]["copied_trade_id"],
                        second_copy["copies"][0]["copied_trade_id"],
                    )
                ).fetchall()
            ]
            after_balances = {
                row["account_id"]: row["balance"]
                for row in connection.execute(
                    "SELECT account_id, balance FROM paper_accounts"
                ).fetchall()
            }
            group_status = connection.execute(
                "SELECT status FROM position_groups WHERE group_id = ?",
                (group["group_id"],)
            ).fetchone()["status"]
            after_executions = [
                tuple(row) for row in connection.execute(
                    """
                    SELECT source_trade_id, status, lease_token, lease_expires_at
                    FROM copy_executions
                    WHERE source_trade_id IN (?, ?)
                    ORDER BY source_trade_id
                    """,
                    (first["trade_id"], second["trade_id"])
                ).fetchall()
            ]

        self.assertEqual(len(trade_states), 4)
        self.assertTrue(all(row[1] == "OPEN" for row in trade_states))
        self.assertTrue(all(row[2] == 0 for row in trade_states))
        self.assertTrue(all(row[3] is None for row in trade_states))
        self.assertTrue(all(row[4] == 0 for row in trade_states))
        self.assertTrue(all(row[5] == 0 for row in trade_states))
        self.assertEqual(after_balances, before_balances)
        self.assertEqual(group_status, "OPEN")
        self.assertEqual(after_executions, before_executions)


    def test_single_and_group_close_reject_boolean_nonfinite_and_overflow_prices(self):
        source = self.open_trade("SOURCE-001", "CLOSE-PRICE-VALIDATION-SOURCE")
        group = create_position_group("SOURCE-001", "XAUUSD", "BUY")
        grouped = open_paper_trade(
            account_id="SOURCE-001",
            client_order_id="CLOSE-PRICE-VALIDATION-GROUP",
            side="BUY",
            entry_price=4000,
            stop_loss=3990,
            symbol="XAUUSD",
            position_group_id=group["group_id"],
        )

        invalid_prices = (True, float("nan"), float("inf"), 10 ** 10000)
        for invalid in invalid_prices:
            with self.subTest(close_type="single", invalid_type=type(invalid).__name__):
                with self.assertRaises(ValueError):
                    close_trade_with_copies(source["trade_id"], invalid)
            with self.subTest(close_type="group", invalid_type=type(invalid).__name__):
                with self.assertRaises(ValueError):
                    close_position_group_with_copies(group["group_id"], invalid)

        with database.get_connection() as connection:
            source_state = connection.execute(
                "SELECT status, realized_pnl FROM trades WHERE trade_id = ?",
                (source["trade_id"],)
            ).fetchone()
            group_trade_state = connection.execute(
                "SELECT status, realized_pnl FROM trades WHERE trade_id = ?",
                (grouped["trade_id"],)
            ).fetchone()
            group_state = connection.execute(
                "SELECT status FROM position_groups WHERE group_id = ?",
                (group["group_id"],)
            ).fetchone()["status"]
            balance = connection.execute(
                "SELECT balance FROM paper_accounts WHERE account_id = 'SOURCE-001'"
            ).fetchone()["balance"]

        self.assertEqual(source_state["status"], "OPEN")
        self.assertEqual(source_state["realized_pnl"], 0)
        self.assertEqual(group_trade_state["status"], "OPEN")
        self.assertEqual(group_trade_state["realized_pnl"], 0)
        self.assertEqual(group_state, "OPEN")
        self.assertEqual(balance, 10000)


    def test_closed_source_recovery_rejects_idempotency_order_owned_by_another_account(self):
        relationship_id = self.create_relationship("REL-WRONG-ACCOUNT-RECOVERY")
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-WRONG-ACCOUNT")
        expected_copy_order_id = f"COPY-{relationship_id}-{source['trade_id']}"

        unrelated = self.open_trade("SOURCE-001", "UNRELATED-ORDER-WRONG-ACCOUNT")
        with database.get_connection() as connection:
            connection.execute(
                "UPDATE trades SET client_order_id = ? WHERE trade_id = ?",
                (expected_copy_order_id, unrelated["trade_id"])
            )

        close_trade_with_copies(source["trade_id"], 4010)
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO copy_executions (
                    copy_execution_id, relationship_id, source_trade_id,
                    status, lease_token, lease_expires_at
                )
                VALUES (
                    'COPY-WRONG-ACCOUNT-RECOVERY', ?, ?, 'PENDING',
                    'interrupted-worker-token', datetime('now', '-1 minute')
                )
                """,
                (relationship_id, source["trade_id"])
            )

        with self.assertRaisesRegex(ValueError, "Only open source trades"):
            replicate_open_trade(source["trade_id"])

        with database.get_connection() as connection:
            execution = connection.execute(
                """
                SELECT status, failure_reason, copied_trade_id,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone()
            unrelated_state = connection.execute(
                """
                SELECT account_id, status, copied_from_trade_id
                FROM trades WHERE trade_id = ?
                """,
                (unrelated["trade_id"],)
            ).fetchone()

        self.assertEqual(execution["status"], "FAILED")
        self.assertIn("ownership or source link mismatch", execution["failure_reason"])
        self.assertIsNone(execution["copied_trade_id"])
        self.assertIsNone(execution["lease_token"])
        self.assertIsNone(execution["lease_expires_at"])
        self.assertEqual(unrelated_state["account_id"], "SOURCE-001")
        self.assertEqual(unrelated_state["status"], "OPEN")
        self.assertIsNone(unrelated_state["copied_from_trade_id"])

    def test_closed_source_recovery_rejects_follower_linked_to_a_different_source(self):
        relationship_id = self.create_relationship("REL-WRONG-SOURCE-RECOVERY")
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-WRONG-SOURCE")
        other_source = self.open_trade("SOURCE-001", "OTHER-SOURCE-ORDER-WRONG-SOURCE")
        expected_copy_order_id = f"COPY-{relationship_id}-{source['trade_id']}"

        unrelated_follower = open_paper_trade(
            account_id="FOLLOWER-001",
            client_order_id="UNRELATED-FOLLOWER-ORDER-WRONG-SOURCE",
            side="BUY",
            entry_price=4000,
            stop_loss=3990,
            symbol="XAUUSD",
        )
        # Model a pre-existing follower position whose source link is
        # inconsistent with the deterministic order ID being reconciled.
        with database.get_connection() as connection:
            connection.execute(
                """
                UPDATE trades
                SET client_order_id = ?, copied_from_trade_id = ?
                WHERE trade_id = ?
                """,
                (
                    expected_copy_order_id,
                    other_source["trade_id"],
                    unrelated_follower["trade_id"],
                )
            )

        close_trade_with_copies(source["trade_id"], 4010)
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO copy_executions (
                    copy_execution_id, relationship_id, source_trade_id,
                    status, lease_token, lease_expires_at
                )
                VALUES (
                    'COPY-WRONG-SOURCE-RECOVERY', ?, ?, 'PENDING',
                    'interrupted-worker-token', datetime('now', '-1 minute')
                )
                """,
                (relationship_id, source["trade_id"])
            )

        with self.assertRaisesRegex(ValueError, "Only open source trades"):
            replicate_open_trade(source["trade_id"])

        with database.get_connection() as connection:
            execution = connection.execute(
                """
                SELECT status, failure_reason, copied_trade_id,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone()
            follower_state = connection.execute(
                """
                SELECT account_id, status, copied_from_trade_id
                FROM trades WHERE trade_id = ?
                """,
                (unrelated_follower["trade_id"],)
            ).fetchone()

        self.assertEqual(execution["status"], "FAILED")
        self.assertIn("ownership or source link mismatch", execution["failure_reason"])
        self.assertIsNone(execution["copied_trade_id"])
        self.assertIsNone(execution["lease_token"])
        self.assertIsNone(execution["lease_expires_at"])
        self.assertEqual(follower_state["account_id"], "FOLLOWER-001")
        self.assertEqual(follower_state["status"], "OPEN")
        self.assertEqual(
            follower_state["copied_from_trade_id"],
            other_source["trade_id"]
        )


    def test_closed_source_recovery_finalizes_existing_copy_after_relationship_stopped(self):
        relationship_id = self.create_relationship(
            "REL-STOPPED-CLOSED-SOURCE-RECOVERY"
        )
        source = self.open_trade(
            "SOURCE-001", "SOURCE-ORDER-STOPPED-RECOVERY"
        )
        copied = replicate_open_trade(source["trade_id"])
        self.assertEqual(copied["successful_copies"], 1)
        copied_trade_id = copied["copies"][0]["copied_trade_id"]

        stopped = update_copy_relationship_status(relationship_id, "STOPPED")
        self.assertEqual(stopped["status"], "STOPPED")

        # Stopping a relationship blocks future copies, not closure or
        # reconciliation of a follower position that already exists.
        close_trade_with_copies(source["trade_id"], 4010)

        with database.get_connection() as connection:
            connection.execute(
                """
                UPDATE copy_executions
                SET status = 'PENDING',
                    copied_trade_id = NULL,
                    lease_token = 'interrupted-stopped-close-worker',
                    lease_expires_at = datetime('now', '-1 minute')
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            )

        with self.assertRaisesRegex(ValueError, "Only open source trades"):
            replicate_open_trade(source["trade_id"])

        with database.get_connection() as connection:
            execution = connection.execute(
                """
                SELECT status, copied_trade_id, lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone()
            follower = connection.execute(
                """
                SELECT account_id, status, copied_from_trade_id
                FROM trades WHERE trade_id = ?
                """,
                (copied_trade_id,)
            ).fetchone()
            copy_count = connection.execute(
                """
                SELECT COUNT(*) AS total FROM trades
                WHERE account_id = 'FOLLOWER-001'
                  AND copied_from_trade_id = ?
                """,
                (source["trade_id"],)
            ).fetchone()["total"]
            relationship_status = connection.execute(
                """
                SELECT status FROM copy_relationships
                WHERE relationship_id = ?
                """,
                (relationship_id,)
            ).fetchone()["status"]

        self.assertEqual(execution["status"], "CLOSED")
        self.assertEqual(execution["copied_trade_id"], copied_trade_id)
        self.assertIsNone(execution["lease_token"])
        self.assertIsNone(execution["lease_expires_at"])
        self.assertEqual(follower["account_id"], "FOLLOWER-001")
        self.assertEqual(follower["status"], "CLOSED")
        self.assertEqual(follower["copied_from_trade_id"], source["trade_id"])
        self.assertEqual(copy_count, 1)
        self.assertEqual(relationship_status, "STOPPED")


    def test_closed_source_recovery_restores_missing_source_link_on_closed_follower(self):
        relationship_id = self.create_relationship(
            "REL-CLOSED-FOLLOWER-MISSING-SOURCE-LINK"
        )
        source = self.open_trade(
            "SOURCE-001", "SOURCE-ORDER-MISSING-SOURCE-LINK"
        )
        copied = replicate_open_trade(source["trade_id"])
        self.assertEqual(copied["successful_copies"], 1)
        copied_trade_id = copied["copies"][0]["copied_trade_id"]

        close_trade_with_copies(source["trade_id"], 4010)

        # Simulate interruption after both trades closed and the execution
        # record became stale, with the follower's source link missing.
        with database.get_connection() as connection:
            connection.execute(
                """
                UPDATE trades
                SET copied_from_trade_id = NULL
                WHERE trade_id = ?
                """,
                (copied_trade_id,)
            )
            connection.execute(
                """
                UPDATE copy_executions
                SET status = 'PENDING',
                    copied_trade_id = NULL,
                    lease_token = 'interrupted-missing-link-worker',
                    lease_expires_at = datetime('now', '-1 minute')
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            )

        with self.assertRaisesRegex(ValueError, "Only open source trades"):
            replicate_open_trade(source["trade_id"])

        with database.get_connection() as connection:
            execution = connection.execute(
                """
                SELECT status, copied_trade_id, lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone()
            follower = connection.execute(
                """
                SELECT account_id, status, copied_from_trade_id
                FROM trades WHERE trade_id = ?
                """,
                (copied_trade_id,)
            ).fetchone()
            copy_count = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM trades
                WHERE account_id = 'FOLLOWER-001'
                  AND client_order_id = ?
                """,
                (f"COPY-{relationship_id}-{source['trade_id']}",)
            ).fetchone()["total"]

        self.assertEqual(execution["status"], "CLOSED")
        self.assertEqual(execution["copied_trade_id"], copied_trade_id)
        self.assertIsNone(execution["lease_token"])
        self.assertIsNone(execution["lease_expires_at"])
        self.assertEqual(follower["account_id"], "FOLLOWER-001")
        self.assertEqual(follower["status"], "CLOSED")
        self.assertEqual(follower["copied_from_trade_id"], source["trade_id"])
        self.assertEqual(copy_count, 1)


    def test_repeated_closed_source_recovery_is_idempotent(self):
        relationship_id = self.create_relationship(
            "REL-REPEATED-CLOSED-SOURCE-RECOVERY"
        )
        source = self.open_trade(
            "SOURCE-001", "SOURCE-ORDER-REPEATED-CLOSED-RECOVERY"
        )
        copied = replicate_open_trade(source["trade_id"])
        self.assertEqual(copied["successful_copies"], 1)
        copied_trade_id = copied["copies"][0]["copied_trade_id"]

        close_trade_with_copies(source["trade_id"], 4010)

        with database.get_connection() as connection:
            connection.execute(
                """
                UPDATE copy_executions
                SET status = 'PENDING',
                    copied_trade_id = NULL,
                    lease_token = 'interrupted-repeat-recovery-worker',
                    lease_expires_at = datetime('now', '-1 minute')
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            )

        with self.assertRaisesRegex(ValueError, "Only open source trades"):
            replicate_open_trade(source["trade_id"])

        with database.get_connection() as connection:
            first_execution = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone())
            first_follower = dict(connection.execute(
                """
                SELECT account_id, status, copied_from_trade_id
                FROM trades WHERE trade_id = ?
                """,
                (copied_trade_id,)
            ).fetchone())

        with self.assertRaisesRegex(ValueError, "Only open source trades"):
            replicate_open_trade(source["trade_id"])

        with database.get_connection() as connection:
            second_execution = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone())
            second_follower = dict(connection.execute(
                """
                SELECT account_id, status, copied_from_trade_id
                FROM trades WHERE trade_id = ?
                """,
                (copied_trade_id,)
            ).fetchone())
            copy_count = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM trades
                WHERE account_id = 'FOLLOWER-001'
                  AND client_order_id = ?
                """,
                (f"COPY-{relationship_id}-{source['trade_id']}",)
            ).fetchone()["total"]

        self.assertEqual(first_execution["status"], "CLOSED")
        self.assertEqual(first_execution["copied_trade_id"], copied_trade_id)
        self.assertIsNone(first_execution["lease_token"])
        self.assertIsNone(first_execution["lease_expires_at"])
        self.assertEqual(second_execution, first_execution)
        self.assertEqual(second_follower, first_follower)
        self.assertEqual(second_follower["status"], "CLOSED")
        self.assertEqual(second_follower["copied_from_trade_id"], source["trade_id"])
        self.assertEqual(copy_count, 1)


    def test_failed_copy_remains_terminal_after_source_closes(self):
        relationship_id = self.create_relationship(
            "REL-FAILED-REMAINS-TERMINAL"
        )
        self.open_trade("FOLLOWER-001", "FOLLOWER-RISK-ORDER-1")
        self.open_trade("FOLLOWER-001", "FOLLOWER-RISK-ORDER-2")
        source = self.open_trade(
            "SOURCE-001", "SOURCE-ORDER-FAILED-REMAINS-TERMINAL"
        )

        result = replicate_open_trade(source["trade_id"])
        self.assertEqual(result["successful_copies"], 0)
        self.assertEqual(result["failed_copies"], 1)
        self.assertEqual(result["copies"][0]["status"], "FAILED")
        self.assertIn("combined open risk", result["copies"][0]["failure_reason"])

        with database.get_connection() as connection:
            before = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone())

        self.assertEqual(before["status"], "FAILED")
        self.assertIsNone(before["copied_trade_id"])
        self.assertIsNone(before["lease_token"])
        self.assertIsNone(before["lease_expires_at"])

        close_trade_with_copies(source["trade_id"], 4010)

        with self.assertRaisesRegex(ValueError, "Only open source trades"):
            replicate_open_trade(source["trade_id"])

        with database.get_connection() as connection:
            after = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone())
            follower_copies = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM trades
                WHERE account_id = 'FOLLOWER-001'
                  AND copied_from_trade_id = ?
                """,
                (source["trade_id"],)
            ).fetchone()["total"]

        self.assertEqual(after, before)
        self.assertEqual(follower_copies, 0)


    def test_failed_copy_is_not_retried_after_follower_risk_relief(self):
        relationship_id = self.create_relationship(
            "REL-FAILED-NO-RETRY-AFTER-RISK-RELIEF"
        )
        first_follower_trade = self.open_trade(
            "FOLLOWER-001", "FOLLOWER-RISK-RELIEF-ORDER-1"
        )
        self.open_trade(
            "FOLLOWER-001", "FOLLOWER-RISK-RELIEF-ORDER-2"
        )
        source = self.open_trade(
            "SOURCE-001", "SOURCE-ORDER-NO-RETRY-AFTER-RISK-RELIEF"
        )

        rejected = replicate_open_trade(source["trade_id"])
        self.assertEqual(rejected["successful_copies"], 0)
        self.assertEqual(rejected["failed_copies"], 1)
        self.assertEqual(rejected["copies"][0]["status"], "FAILED")

        with database.get_connection() as connection:
            before = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone())

        self.assertEqual(before["status"], "FAILED")
        self.assertIsNone(before["copied_trade_id"])
        self.assertIsNone(before["lease_token"])
        self.assertIsNone(before["lease_expires_at"])

        # Free follower risk after the initial rejection. A terminal FAILED
        # execution must not be retried merely because capacity is available.
        closed = close_trade_with_copies(
            first_follower_trade["trade_id"], 4010
        )
        self.assertEqual(closed["status"], "CLOSED")

        retried = replicate_open_trade(source["trade_id"])
        self.assertEqual(retried["successful_copies"], 0)
        self.assertEqual(retried["failed_copies"], 1)
        self.assertEqual(retried["copies"][0]["status"], "FAILED")
        self.assertTrue(retried["copies"][0]["duplicate_prevented"])

        with database.get_connection() as connection:
            after = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone())
            follower_copies = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM trades
                WHERE account_id = 'FOLLOWER-001'
                  AND copied_from_trade_id = ?
                """,
                (source["trade_id"],)
            ).fetchone()["total"]

        self.assertEqual(after, before)
        self.assertEqual(follower_copies, 0)


    def test_failed_copy_remains_terminal_after_relationship_pause_and_resume(self):
        relationship_id = self.create_relationship(
            "REL-FAILED-TERMINAL-AFTER-RESUME"
        )
        self.open_trade("FOLLOWER-001", "FOLLOWER-RESUME-RISK-ORDER-1")
        self.open_trade("FOLLOWER-001", "FOLLOWER-RESUME-RISK-ORDER-2")
        source = self.open_trade(
            "SOURCE-001", "SOURCE-ORDER-FAILED-TERMINAL-AFTER-RESUME"
        )

        rejected = replicate_open_trade(source["trade_id"])
        self.assertEqual(rejected["successful_copies"], 0)
        self.assertEqual(rejected["failed_copies"], 1)
        self.assertEqual(rejected["copies"][0]["status"], "FAILED")

        with database.get_connection() as connection:
            before = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone())

        paused = update_copy_relationship_status(relationship_id, "PAUSED")
        self.assertEqual(paused["status"], "PAUSED")
        resumed = update_copy_relationship_status(relationship_id, "ACTIVE")
        self.assertEqual(resumed["status"], "ACTIVE")

        retried = replicate_open_trade(source["trade_id"])
        self.assertEqual(retried["eligible_followers"], 1)
        self.assertEqual(retried["successful_copies"], 0)
        self.assertEqual(retried["failed_copies"], 1)
        self.assertEqual(retried["copies"][0]["status"], "FAILED")
        self.assertTrue(retried["copies"][0]["duplicate_prevented"])

        with database.get_connection() as connection:
            after = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone())
            follower_copies = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM trades
                WHERE account_id = 'FOLLOWER-001'
                  AND copied_from_trade_id = ?
                """,
                (source["trade_id"],)
            ).fetchone()["total"]

        self.assertEqual(after, before)
        self.assertEqual(follower_copies, 0)


    def test_failed_copy_does_not_adopt_later_orphan_follower_trade(self):
        relationship_id = self.create_relationship(
            "REL-FAILED-DOES-NOT-ADOPT-ORPHAN"
        )
        risk_position_one = self.open_trade(
            "FOLLOWER-001", "FOLLOWER-ORPHAN-RISK-ORDER-1"
        )
        risk_position_two = self.open_trade(
            "FOLLOWER-001", "FOLLOWER-ORPHAN-RISK-ORDER-2"
        )
        source = self.open_trade(
            "SOURCE-001", "SOURCE-ORDER-FAILED-ORPHAN-ADOPTION"
        )

        rejected = replicate_open_trade(source["trade_id"])
        self.assertEqual(rejected["failed_copies"], 1)
        self.assertEqual(rejected["copies"][0]["status"], "FAILED")
        copy_order_id = f"COPY-{relationship_id}-{source['trade_id']}"

        # Release the follower's existing risk budget through normal close
        # operations. The orphan position is therefore valid under the same
        # 1% guard used by production paper execution.
        close_trade_with_copies(risk_position_one["trade_id"], 4000)
        close_trade_with_copies(risk_position_two["trade_id"], 4000)

        # Simulate a later, independently created follower position using the
        # deterministic copy order ID after the original copy has failed.
        orphan = open_paper_trade(
            account_id="FOLLOWER-001",
            client_order_id=copy_order_id,
            side="BUY",
            entry_price=4000,
            stop_loss=3990,
            symbol="XAUUSD"
        )

        with database.get_connection() as connection:
            before = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone())

        retried = replicate_open_trade(source["trade_id"])
        self.assertEqual(retried["successful_copies"], 0)
        self.assertEqual(retried["failed_copies"], 1)
        self.assertEqual(retried["copies"][0]["status"], "FAILED")
        self.assertTrue(retried["copies"][0]["duplicate_prevented"])

        with database.get_connection() as connection:
            after = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone())
            orphan_row = connection.execute(
                """
                SELECT account_id, status, copied_from_trade_id
                FROM trades WHERE trade_id = ?
                """,
                (orphan["trade_id"],)
            ).fetchone()

        self.assertEqual(after, before)
        self.assertEqual(orphan_row["account_id"], "FOLLOWER-001")
        self.assertEqual(orphan_row["status"], "OPEN")
        self.assertIsNone(orphan_row["copied_from_trade_id"])


    def test_mixed_multi_follower_copy_outcomes_remain_independent_on_retry(self):
        # One follower is already at its 1% combined-risk ceiling; the other
        # has available capacity. A rejection for one must not block the other.
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO paper_accounts
                    (account_id, starting_balance, balance, risk_profile)
                VALUES ('FOLLOWER-002', 5000, 5000, 'STANDARD')
                """
            )
            connection.execute(
                """
                INSERT INTO copy_relationships (
                    relationship_id, source_account_id, follower_account_id
                )
                VALUES
                    ('REL-MIXED-001', 'SOURCE-001', 'FOLLOWER-001'),
                    ('REL-MIXED-002', 'SOURCE-001', 'FOLLOWER-002')
                """
            )

        self.open_trade("FOLLOWER-001", "FOLLOWER-MIXED-RISK-ORDER-1")
        self.open_trade("FOLLOWER-001", "FOLLOWER-MIXED-RISK-ORDER-2")
        source = self.open_trade("SOURCE-001", "SOURCE-ORDER-MIXED-FOLLOWERS")

        first = replicate_open_trade(source["trade_id"])
        self.assertEqual(first["eligible_followers"], 2)
        self.assertEqual(first["successful_copies"], 1)
        self.assertEqual(first["failed_copies"], 1)
        first_by_follower = {
            item["follower_account_id"]: item for item in first["copies"]
        }
        self.assertEqual(first_by_follower["FOLLOWER-001"]["status"], "FAILED")
        self.assertEqual(first_by_follower["FOLLOWER-002"]["status"], "COPIED")

        with database.get_connection() as connection:
            before = {
                row["follower_account_id"]: dict(row)
                for row in connection.execute(
                    """
                    SELECT cr.follower_account_id, ce.status,
                           ce.copied_trade_id, ce.failure_reason,
                           ce.lease_token, ce.lease_expires_at
                    FROM copy_executions ce
                    JOIN copy_relationships cr
                      ON cr.relationship_id = ce.relationship_id
                    WHERE ce.source_trade_id = ?
                    ORDER BY cr.follower_account_id
                    """,
                    (source["trade_id"],)
                ).fetchall()
            }

        second = replicate_open_trade(source["trade_id"])
        self.assertEqual(second["eligible_followers"], 2)
        self.assertEqual(second["successful_copies"], 0)
        self.assertEqual(second["failed_copies"], 1)
        second_by_follower = {
            item["follower_account_id"]: item for item in second["copies"]
        }
        self.assertEqual(second_by_follower["FOLLOWER-001"]["status"], "FAILED")
        self.assertTrue(
            second_by_follower["FOLLOWER-001"]["duplicate_prevented"]
        )
        self.assertEqual(
            second_by_follower["FOLLOWER-002"]["status"], "DUPLICATE"
        )
        self.assertTrue(
            second_by_follower["FOLLOWER-002"]["duplicate_prevented"]
        )

        with database.get_connection() as connection:
            after = {
                row["follower_account_id"]: dict(row)
                for row in connection.execute(
                    """
                    SELECT cr.follower_account_id, ce.status,
                           ce.copied_trade_id, ce.failure_reason,
                           ce.lease_token, ce.lease_expires_at
                    FROM copy_executions ce
                    JOIN copy_relationships cr
                      ON cr.relationship_id = ce.relationship_id
                    WHERE ce.source_trade_id = ?
                    ORDER BY cr.follower_account_id
                    """,
                    (source["trade_id"],)
                ).fetchall()
            }
            follower_copy_counts = {
                row["account_id"]: row["total"]
                for row in connection.execute(
                    """
                    SELECT account_id, COUNT(*) AS total
                    FROM trades
                    WHERE copied_from_trade_id = ?
                    GROUP BY account_id
                    """,
                    (source["trade_id"],)
                ).fetchall()
            }

        self.assertEqual(after, before)
        self.assertEqual(follower_copy_counts, {"FOLLOWER-002": 1})
        self.assertEqual(after["FOLLOWER-001"]["status"], "FAILED")
        self.assertEqual(after["FOLLOWER-002"]["status"], "COPIED")


    def test_source_close_preserves_mixed_follower_copy_outcomes(self):
        # The first follower is rejected by its risk ceiling; the second
        # receives a valid copy. Closing the source must close only the
        # committed copy and must not rewrite the terminal FAILED execution.
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO paper_accounts
                    (account_id, starting_balance, balance, risk_profile)
                VALUES ('FOLLOWER-002', 5000, 5000, 'STANDARD')
                """
            )
            connection.execute(
                """
                INSERT INTO copy_relationships (
                    relationship_id, source_account_id, follower_account_id
                )
                VALUES
                    ('REL-MIXED-CLOSE-001', 'SOURCE-001', 'FOLLOWER-001'),
                    ('REL-MIXED-CLOSE-002', 'SOURCE-001', 'FOLLOWER-002')
                """
            )

        self.open_trade("FOLLOWER-001", "FOLLOWER-MIXED-CLOSE-RISK-1")
        self.open_trade("FOLLOWER-001", "FOLLOWER-MIXED-CLOSE-RISK-2")
        source = self.open_trade(
            "SOURCE-001", "SOURCE-ORDER-MIXED-FOLLOWER-CLOSE"
        )

        copied = replicate_open_trade(source["trade_id"])
        self.assertEqual(copied["successful_copies"], 1)
        self.assertEqual(copied["failed_copies"], 1)
        by_follower = {
            item["follower_account_id"]: item for item in copied["copies"]
        }
        failed = by_follower["FOLLOWER-001"]
        successful = by_follower["FOLLOWER-002"]
        self.assertEqual(failed["status"], "FAILED")
        self.assertEqual(successful["status"], "COPIED")
        successful_trade_id = successful["copied_trade_id"]

        with database.get_connection() as connection:
            failed_before = dict(connection.execute(
                """
                SELECT status, copied_trade_id, failure_reason,
                       lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = 'REL-MIXED-CLOSE-001'
                  AND source_trade_id = ?
                """,
                (source["trade_id"],)
            ).fetchone())

        self.assertEqual(failed_before["status"], "FAILED")
        close_result = close_trade_with_copies(source["trade_id"], 4010)
        self.assertEqual(close_result["status"], "CLOSED")

        with database.get_connection() as connection:
            executions = {
                row["relationship_id"]: dict(row)
                for row in connection.execute(
                    """
                    SELECT relationship_id, status, copied_trade_id,
                           failure_reason, lease_token, lease_expires_at
                    FROM copy_executions
                    WHERE source_trade_id = ?
                    ORDER BY relationship_id
                    """,
                    (source["trade_id"],)
                ).fetchall()
            }
            trades = {
                row["trade_id"]: dict(row)
                for row in connection.execute(
                    """
                    SELECT trade_id, account_id, status, copied_from_trade_id
                    FROM trades
                    WHERE trade_id IN (?, ?)
                    """,
                    (source["trade_id"], successful_trade_id)
                ).fetchall()
            }

        self.assertEqual(executions["REL-MIXED-CLOSE-001"]["status"], "FAILED")
        self.assertEqual(
            executions["REL-MIXED-CLOSE-001"]["copied_trade_id"],
            failed_before["copied_trade_id"]
        )
        self.assertEqual(
            executions["REL-MIXED-CLOSE-001"]["failure_reason"],
            failed_before["failure_reason"]
        )
        self.assertIsNone(executions["REL-MIXED-CLOSE-001"]["lease_token"])
        self.assertIsNone(executions["REL-MIXED-CLOSE-001"]["lease_expires_at"])
        self.assertEqual(executions["REL-MIXED-CLOSE-002"]["status"], "CLOSED")
        self.assertEqual(
            executions["REL-MIXED-CLOSE-002"]["copied_trade_id"],
            successful_trade_id
        )
        self.assertEqual(trades[source["trade_id"]]["status"], "CLOSED")
        self.assertEqual(trades[successful_trade_id]["status"], "CLOSED")
        self.assertEqual(
            trades[successful_trade_id]["copied_from_trade_id"],
            source["trade_id"]
        )

        with self.assertRaisesRegex(ValueError, "Only open source trades"):
            replicate_open_trade(source["trade_id"])

        with database.get_connection() as connection:
            after_retry = {
                row["relationship_id"]: dict(row)
                for row in connection.execute(
                    """
                    SELECT relationship_id, status, copied_trade_id,
                           failure_reason, lease_token, lease_expires_at
                    FROM copy_executions
                    WHERE source_trade_id = ?
                    ORDER BY relationship_id
                    """,
                    (source["trade_id"],)
                ).fetchall()
            }
            copy_counts = {
                row["account_id"]: row["total"]
                for row in connection.execute(
                    """
                    SELECT account_id, COUNT(*) AS total
                    FROM trades
                    WHERE copied_from_trade_id = ?
                    GROUP BY account_id
                    """,
                    (source["trade_id"],)
                ).fetchall()
            }

        self.assertEqual(after_retry, executions)
        self.assertEqual(copy_counts, {"FOLLOWER-002": 1})


    def test_source_close_closes_existing_copy_after_relationship_stops(self):
        # Stopping a relationship blocks future replication, but it must not
        # orphan a follower position that was already copied successfully.
        relationship_id = self.create_relationship(
            "REL-STOPPED-EXISTING-COPY-CLOSE"
        )
        source = self.open_trade(
            "SOURCE-001", "SOURCE-ORDER-STOPPED-EXISTING-COPY-CLOSE"
        )

        copied = replicate_open_trade(source["trade_id"])
        self.assertEqual(copied["successful_copies"], 1)
        follower_trade_id = copied["copies"][0]["copied_trade_id"]

        stopped = update_copy_relationship_status(relationship_id, "STOPPED")
        self.assertEqual(stopped["status"], "STOPPED")

        closed = close_trade_with_copies(source["trade_id"], 4010)
        self.assertEqual(closed["status"], "CLOSED")

        with database.get_connection() as connection:
            follower = connection.execute(
                """
                SELECT account_id, status, copied_from_trade_id
                FROM trades WHERE trade_id = ?
                """,
                (follower_trade_id,)
            ).fetchone()
            execution = connection.execute(
                """
                SELECT status, copied_trade_id, lease_token, lease_expires_at
                FROM copy_executions
                WHERE relationship_id = ? AND source_trade_id = ?
                """,
                (relationship_id, source["trade_id"])
            ).fetchone()
            relationship = connection.execute(
                """
                SELECT status FROM copy_relationships
                WHERE relationship_id = ?
                """,
                (relationship_id,)
            ).fetchone()

        self.assertEqual(follower["account_id"], "FOLLOWER-001")
        self.assertEqual(follower["status"], "CLOSED")
        self.assertEqual(follower["copied_from_trade_id"], source["trade_id"])
        self.assertEqual(execution["status"], "CLOSED")
        self.assertEqual(execution["copied_trade_id"], follower_trade_id)
        self.assertIsNone(execution["lease_token"])
        self.assertIsNone(execution["lease_expires_at"])
        self.assertEqual(relationship["status"], "STOPPED")


if __name__ == "__main__":
    unittest.main()
 
