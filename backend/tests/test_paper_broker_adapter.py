import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import database
from app.database import init_db
from app.execution import create_paper_account
from app.paper_broker import PaperOrderIntent, SimulatedPaperBroker
from app.risk import RiskError


class SimulatedPaperBrokerTests(unittest.TestCase):
    def setUp(self):
        self.maintenance_clock = patch(
            "app.safety.is_maintenance_window", return_value=False
        )
        self.maintenance_clock.start()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "paper-broker-test.db"
        init_db()
        with patch.dict("os.environ", {"TAIMOBOT_ADMIN_EMAILS": "paper-broker-tests@taimobot.local"}):
            from app.safety import deactivate_emergency_stop
            deactivate_emergency_stop()
        create_paper_account("BROKER-TEST-001", 10000)
        self.broker = SimulatedPaperBroker()

    def tearDown(self):
        from app.safety import deactivate_emergency_stop
        deactivate_emergency_stop()
        self.maintenance_clock.stop()
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def intent(self, order_id):
        return PaperOrderIntent(
            account_id="BROKER-TEST-001",
            client_order_id=order_id,
            symbol="XAUUSD",
            side="BUY",
            entry_price=4000,
            stop_loss=3990,
        )

    def test_simulated_order_returns_fill_and_persisted_position(self):
        result = self.broker.place_order(self.intent("SIM-ORDER-001"))
        self.assertEqual(result["platform"], "SIMULATED")
        self.assertEqual(result["order_status"], "FILLED")
        self.assertEqual(result["mode"], "paper_trading")
        self.assertFalse(result["external_broker_connected"])
        self.assertEqual(result["position"]["symbol"], "XAUUSD")
        self.assertEqual(result["position"]["status"], "OPEN")
        self.assertTrue(result["intent_id"])
        self.assertTrue(result["fill_id"])

        with database.get_connection() as connection:
            stored = connection.execute(
                "SELECT status, client_order_id FROM trades WHERE trade_id = ?",
                (result["position"]["trade_id"],),
            ).fetchone()
        self.assertEqual(stored["status"], "OPEN")
        self.assertEqual(stored["client_order_id"], "SIM-ORDER-001")

    def test_combined_open_risk_cap_is_enforced_across_adapter_orders(self):
        first = self.broker.place_order(self.intent("SIM-RISK-001"))
        second = self.broker.place_order(self.intent("SIM-RISK-002"))
        self.assertAlmostEqual(first["position"]["risk_amount"], 50)
        self.assertAlmostEqual(second["position"]["total_open_risk"], 100)

        with self.assertRaises(RiskError):
            self.broker.place_order(self.intent("SIM-RISK-003"))

        with database.get_connection() as connection:
            count = connection.execute(
                "SELECT COUNT(*) AS total FROM trades WHERE account_id = ? AND status = 'OPEN'",
                ("BROKER-TEST-001",),
            ).fetchone()["total"]
        self.assertEqual(count, 2)

    def test_non_xauusd_instrument_is_rejected_before_execution(self):
        intent = PaperOrderIntent(
            account_id="BROKER-TEST-001",
            client_order_id="SIM-ORDER-EURUSD",
            symbol="EURUSD",
            side="BUY",
            entry_price=1.1,
            stop_loss=1.09,
        )
        with self.assertRaisesRegex(ValueError, "XAUUSD only"):
            self.broker.place_order(intent)

        with database.get_connection() as connection:
            count = connection.execute(
                "SELECT COUNT(*) AS total FROM trades"
            ).fetchone()["total"]
        self.assertEqual(count, 0)

    def test_duplicate_order_id_is_rejected_without_second_position(self):
        self.broker.place_order(self.intent("SIM-DUPLICATE"))
        with self.assertRaisesRegex(ValueError, "Duplicate order ID"):
            self.broker.place_order(self.intent("SIM-DUPLICATE"))

        with database.get_connection() as connection:
            count = connection.execute(
                "SELECT COUNT(*) AS total FROM trades WHERE client_order_id = ?",
                ("SIM-DUPLICATE",),
            ).fetchone()["total"]
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
