import sqlite3
import unittest

from app.database import ensure_market_observation_schema
from app.market_observation_store import (
    inspect_market_observation_coverage,
    list_market_observations,
    save_market_observation,
)


class MarketObservationQueryValidationTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        ensure_market_observation_schema(self.connection)
        save_market_observation(
            self.connection,
            {
                "symbol": "EURUSD",
                "timeframe": "M15",
                "timestamp": "2026-12-03T08:15:00Z",
                "open": 1.10,
                "high": 1.12,
                "low": 1.09,
                "close": 1.11,
                "volume": 10,
                "source": "test-feed",
            },
        )

    def tearDown(self):
        self.connection.close()

    def test_history_symbol_filter_normalizes_case_and_whitespace(self):
        rows = list_market_observations(
            self.connection, symbol="  eurusd  ", timeframe="M15"
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["symbol"], "EURUSD")
        self.assertFalse(rows[0]["execution_eligible"])

    def test_history_rejects_symbols_outside_observation_catalogue(self):
        with self.assertRaisesRegex(ValueError, "approved observation catalogue"):
            list_market_observations(self.connection, symbol="USDJPY")

    def test_history_rejects_unsupported_timeframe(self):
        with self.assertRaisesRegex(ValueError, "Unsupported observation timeframe"):
            list_market_observations(self.connection, timeframe="M2")

    def test_coverage_rejects_symbols_outside_observation_catalogue(self):
        with self.assertRaisesRegex(ValueError, "approved observation catalogue"):
            inspect_market_observation_coverage(self.connection, "USDJPY", "M15")

    def test_coverage_rejects_unsupported_timeframe(self):
        with self.assertRaisesRegex(ValueError, "Unsupported observation timeframe"):
            inspect_market_observation_coverage(self.connection, "EURUSD", "M2")


if __name__ == "__main__":
    unittest.main()
