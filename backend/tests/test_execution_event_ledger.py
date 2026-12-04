import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from app import database, safety
from app.database import init_db
from app.event_ledger import append_execution_event, list_execution_events
from app.copy_trading import close_trade_with_copies, close_position_group_with_copies
from app.execution import (
    close_paper_trade, close_position_group,
    create_paper_account, create_position_group, open_paper_trade,
)


class DurableExecutionEventLedgerTests(unittest.TestCase):
    def setUp(self):
        maintenance_patch = patch.object(safety, "is_maintenance_window", return_value=False)
        maintenance_patch.start()
        self.addCleanup(maintenance_patch.stop)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "events.db"
        init_db()
        create_paper_account("EVENT-TEST-001", 10000)

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_open_and_close_append_ordered_lifecycle_and_risk_evidence(self):
        opened = open_paper_trade(
            "EVENT-TEST-001", "EVENT-ORDER-001", "BUY", 4000, 3990
        )
        closed = close_paper_trade(opened["trade_id"], 4010)
        events = list_execution_events("EVENT-TEST-001")

        self.assertEqual(
            [event["event_type"] for event in events],
            ["ORDER_ACCEPTED", "RISK_APPROVED", "POSITION_OPENED", "POSITION_CLOSED"],
        )
        self.assertEqual(
            [event["sequence"] for event in events],
            sorted(event["sequence"] for event in events),
        )
        self.assertEqual(events[1]["payload"]["risk_amount"], opened["risk_amount"])
        self.assertEqual(events[3]["payload"]["net_realized_pnl"], closed["realized_pnl"])
        self.assertEqual(events[3]["trade_id"], opened["trade_id"])
        self.assertEqual(events[3]["payload"]["balance_after"], closed["new_balance"])

    def test_group_close_records_each_position_and_group_summary(self):
        group = create_position_group("EVENT-TEST-001", "XAUUSD", "BUY")
        first = open_paper_trade(
            "EVENT-TEST-001", "EVENT-GROUP-001", "BUY", 4000, 3990,
            position_group_id=group["group_id"],
        )
        second = open_paper_trade(
            "EVENT-TEST-001", "EVENT-GROUP-002", "BUY", 4000, 3990,
            position_group_id=group["group_id"],
        )
        close_position_group(group["group_id"], 4010)
        events = list_execution_events("EVENT-TEST-001")
        group_events = [event for event in events if event["event_type"] == "POSITION_GROUP_CLOSED"]
        closed_events = [event for event in events if event["event_type"] == "POSITION_CLOSED"]

        self.assertEqual(len(closed_events), 2)
        self.assertEqual({event["trade_id"] for event in closed_events}, {first["trade_id"], second["trade_id"]})
        self.assertEqual(len(group_events), 1)
        self.assertEqual(group_events[0]["payload"]["closed_positions"], 2)
        self.assertEqual(group_events[0]["group_id"], group["group_id"])

    def test_copy_close_wrapper_records_cost_aware_net_pnl(self):
        opened = open_paper_trade(
            "EVENT-TEST-001", "EVENT-COPY-CLOSE-001", "BUY", 4000, 3990
        )
        result = close_trade_with_copies(
            opened["trade_id"], 4010,
            spread_cost=1.0, commission_cost=0.5, swap_cost=0.25,
        )
        events = list_execution_events("EVENT-TEST-001")
        closed = [event for event in events if event["event_type"] == "POSITION_CLOSED"][-1]

        self.assertEqual(closed["trade_id"], opened["trade_id"])
        self.assertEqual(closed["payload"]["gross_realized_pnl"], 50.0)
        self.assertEqual(closed["payload"]["spread_cost"], 1.0)
        self.assertEqual(closed["payload"]["commission_cost"], 0.5)
        self.assertEqual(closed["payload"]["swap_cost"], 0.25)
        self.assertEqual(closed["payload"]["net_realized_pnl"], 48.25)
        self.assertEqual(closed["payload"]["net_realized_pnl"], result["realized_pnl"])

    def test_copy_group_close_records_cost_allocation_and_net_summary(self):
        group = create_position_group("EVENT-TEST-001", "XAUUSD", "BUY")
        first = open_paper_trade(
            "EVENT-TEST-001", "EVENT-COPY-GROUP-001", "BUY", 4000, 3990,
            position_group_id=group["group_id"],
        )
        second = open_paper_trade(
            "EVENT-TEST-001", "EVENT-COPY-GROUP-002", "BUY", 4000, 3990,
            position_group_id=group["group_id"],
        )
        result = close_position_group_with_copies(
            group["group_id"], 4010, spread_cost=2.0, commission_cost=1.0
        )
        events = list_execution_events("EVENT-TEST-001")
        group_event = [event for event in events if event["event_type"] == "POSITION_GROUP_CLOSED"][-1]
        closed = [event for event in events if event["event_type"] == "POSITION_CLOSED"][-2:]

        self.assertEqual(group_event["payload"]["closed_positions"], 2)
        self.assertEqual(set(group_event["payload"]["closed_trade_ids"]), {first["trade_id"], second["trade_id"]})
        self.assertEqual(group_event["payload"]["gross_realized_pnl"], 100.0)
        self.assertEqual(group_event["payload"]["spread_cost"], 2.0)
        self.assertEqual(group_event["payload"]["commission_cost"], 1.0)
        self.assertEqual(group_event["payload"]["net_realized_pnl"], 97.0)
        self.assertEqual(group_event["payload"]["net_realized_pnl"], result["realized_pnl"])
        self.assertTrue(all("net_realized_pnl" in event["payload"] for event in closed))

    def test_events_cannot_be_updated_or_deleted(self):
        opened = open_paper_trade(
            "EVENT-TEST-001", "EVENT-IMMUTABLE-001", "BUY", 4000, 3990
        )
        with database.get_connection() as connection:
            with self.assertRaisesRegex(Exception, "append-only"):
                connection.execute(
                    "UPDATE execution_events SET event_type = 'POSITION_CLOSED' WHERE trade_id = ?",
                    (opened["trade_id"],),
                )
            with self.assertRaisesRegex(Exception, "append-only"):
                connection.execute(
                    "DELETE FROM execution_events WHERE trade_id = ?",
                    (opened["trade_id"],),
                )


    def test_history_limit_returns_newest_events_in_ascending_order(self):
        with database.get_connection() as connection:
            for index in range(105):
                append_execution_event(
                    connection, "ORDER_ACCEPTED", "EVENT-TEST-001",
                    {"index": index},
                )

        events = list_execution_events("EVENT-TEST-001", limit=100)

        self.assertEqual(len(events), 100)
        self.assertEqual(events[0]["payload"]["index"], 5)
        self.assertEqual(events[-1]["payload"]["index"], 104)
        sequences = [event["sequence"] for event in events]
        self.assertEqual(sequences, sorted(sequences))

    def test_event_read_limit_is_validated(self):
        with self.assertRaisesRegex(ValueError, "Limit"):
            list_execution_events("EVENT-TEST-001", limit=0)
        with self.assertRaisesRegex(ValueError, "Limit"):
            list_execution_events("EVENT-TEST-001", limit=True)


if __name__ == "__main__":
    unittest.main()
