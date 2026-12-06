import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from app import database
from app.database import init_db
from app.main import safety_status
from app.safety import (
    activate_emergency_stop,
    deactivate_emergency_stop,
    is_emergency_stop_active,
)


class PersistentEmergencyStopTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "safety.db"
        init_db()
        deactivate_emergency_stop()

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()


    def test_safety_status_blocks_new_orders_during_maintenance(self):
        with patch("app.main.is_emergency_stop_active", return_value=False), patch(
            "app.main.is_maintenance_window", return_value=True
        ), patch(
            "app.main.get_maintenance_status",
            return_value={"last_run_date": None, "last_run_status": "NOT_RUN"},
        ):
            status = safety_status()

        self.assertTrue(status["maintenance_window_active"])
        self.assertFalse(status["new_orders_allowed"])
        self.assertEqual(status["block_reason"], "DAILY_MAINTENANCE")
        self.assertEqual(status["trading_mode"], "paper")

    def test_safety_status_allows_new_orders_outside_maintenance_when_stop_off(self):
        with patch("app.main.is_emergency_stop_active", return_value=False), patch(
            "app.main.is_maintenance_window", return_value=False
        ), patch(
            "app.main.get_maintenance_status",
            return_value={"last_run_date": "2026-11-15", "last_run_status": "COMPLETE"},
        ):
            status = safety_status()

        self.assertFalse(status["maintenance_window_active"])
        self.assertTrue(status["new_orders_allowed"])
        self.assertIsNone(status["block_reason"])

    def test_resume_keeps_new_orders_blocked_during_maintenance(self):
        with patch("app.safety.is_maintenance_window", return_value=True):
            result = deactivate_emergency_stop()

        self.assertFalse(result["emergency_stop"])
        self.assertTrue(result["maintenance_window_active"])
        self.assertFalse(result["new_orders_allowed"])
        self.assertEqual(result["block_reason"], "DAILY_MAINTENANCE")
        self.assertIn("remain blocked", result["message"])

    def test_resume_allows_new_orders_outside_maintenance(self):
        with patch("app.safety.is_maintenance_window", return_value=False):
            result = deactivate_emergency_stop()

        self.assertFalse(result["emergency_stop"])
        self.assertFalse(result["maintenance_window_active"])
        self.assertTrue(result["new_orders_allowed"])
        self.assertIsNone(result["block_reason"])

    def test_emergency_stop_survives_database_reinitialization(self):
        result = activate_emergency_stop()
        self.assertTrue(result["emergency_stop"])
        self.assertTrue(is_emergency_stop_active())

        # Re-running startup migrations must not silently clear the stop.
        init_db()
        self.assertTrue(is_emergency_stop_active())

        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT emergency_stop_active FROM system_safety_state "
                "WHERE singleton_id = 1"
            ).fetchone()
        self.assertEqual(row["emergency_stop_active"], 1)

    def test_missing_safety_state_fails_closed_and_can_be_repaired(self):
        with database.get_connection() as connection:
            connection.execute("DELETE FROM system_safety_state")

        self.assertTrue(is_emergency_stop_active())
        result = deactivate_emergency_stop()
        self.assertFalse(result["emergency_stop"])
        self.assertFalse(is_emergency_stop_active())

    def test_state_is_visible_across_independent_database_connections(self):
        activate_emergency_stop()
        with database.get_connection() as first:
            first_value = first.execute(
                "SELECT emergency_stop_active FROM system_safety_state"
            ).fetchone()["emergency_stop_active"]
        with database.get_connection() as second:
            second_value = second.execute(
                "SELECT emergency_stop_active FROM system_safety_state"
            ).fetchone()["emergency_stop_active"]

        self.assertEqual(first_value, 1)
        self.assertEqual(second_value, 1)

    def test_initial_safety_singleton_is_seeded_once_and_defaults_to_safe(self):
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT singleton_id, emergency_stop_active "
                "FROM system_safety_state ORDER BY singleton_id"
            ).fetchall()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["singleton_id"], 1)
        self.assertEqual(rows[0]["emergency_stop_active"], 0)

        init_db()
        with database.get_connection() as connection:
            rows_after = connection.execute(
                "SELECT singleton_id, emergency_stop_active "
                "FROM system_safety_state ORDER BY singleton_id"
            ).fetchall()

        self.assertEqual(len(rows_after), 1)
        self.assertEqual(rows_after[0]["singleton_id"], 1)
        self.assertEqual(rows_after[0]["emergency_stop_active"], 0)


if __name__ == "__main__":
    unittest.main()
