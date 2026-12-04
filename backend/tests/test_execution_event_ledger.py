import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import database
from app.database import init_db
from app.event_ledger import list_execution_events
from app.execution import (
    close_paper_trade, close_position_group,
    create_paper_account, create_position_group, open_paper_trade,
)


class DurableExecutionEventLedgerTests(unittest.TestCase):
    def setUp(self):
        self.maintenance_clock = patch(\"app.safety.is_maintenance_window\", return_value=False)
        self.maintenance_clock.start()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "events.db"
        init_db()
        create_paper_account("EVENT-TEST-001", 10000)

    def tearDown(self):
        self.maintenance_clock.stop()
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

    def test_event_read_limit_is_validated(self):
        with self.assertRaisesRegex(ValueError, "Limit"):
            list_execution_events("EVENT-TEST-001", limit=0)
        with self.assertRaisesRegex(ValueError, "Limit"):
            list_execution_events("EVENT-TEST-001", limit=True)


if __name__ == "__main__":
    unittest.main()
