import sqlite3
import unittest
from datetime import datetime, timezone

from app.database import ensure_market_observation_schema
from app.market_observation_store import (
    inspect_market_observation_quality,
    save_market_observation,
)


class MarketObservationQualityRegressionTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        ensure_market_observation_schema(self.connection)

    def tearDown(self):
        self.connection.close()

    def add_candle(self, timestamp):
        save_market_observation(
            self.connection,
            {
                "symbol": "1HZ100V",
                "timeframe": "M1",
                "timestamp": timestamp,
                "open": 100,
                "high": 102,
                "low": 99,
                "close": 101,
                "volume": 0,
                "source": "deriv",
            },
        )

    def test_empty_series_is_no_data_and_stale(self):
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["status"], "NO_DATA")
        self.assertTrue(report["stale"])
        self.assertFalse(report["future_data"])
        self.assertFalse(report["execution_eligible"])

    def test_recent_aligned_series_is_fresh(self):
        self.add_candle("2026-12-02T11:58:00+00:00")
        self.add_candle("2026-12-02T11:59:00+00:00")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["status"], "FRESH")
        self.assertFalse(report["stale"])
        self.assertFalse(report["future_data"])
        self.assertEqual(report["missing_candle_count"], 0)

    def test_old_latest_observation_is_stale(self):
        self.add_candle("2026-12-02T11:55:00+00:00")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["status"], "STALE")
        self.assertTrue(report["stale"])
        self.assertEqual(report["age_seconds"], 300)

    def test_future_timestamp_is_reported_and_blocks_freshness(self):
        self.add_candle("2026-12-02T12:01:00+00:00")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["status"], "FUTURE_DATA")
        self.assertTrue(report["stale"])
        self.assertTrue(report["future_data"])
        self.assertEqual(report["future_observation_count"], 1)
        self.assertEqual(report["future_by_seconds"], 60)

    def test_unaligned_timestamp_is_invalid_cadence(self):
        self.add_candle("2026-12-02T11:59:30+00:00")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["status"], "INVALID_CADENCE")
        self.assertTrue(report["stale"])
        self.assertEqual(report["unaligned_observation_count"], 1)

    def test_missing_candles_are_counted_without_misclassifying_freshness(self):
        self.add_candle("2026-12-02T11:57:00+00:00")
        self.add_candle("2026-12-02T12:00:00+00:00")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, 30, tzinfo=timezone.utc),
        )
        self.assertEqual(report["status"], "GAPS_DETECTED")
        self.assertFalse(report["stale"])
        self.assertEqual(report["missing_interval_count"], 1)
        self.assertEqual(report["missing_candle_count"], 2)

    def test_diagnostic_rejects_naive_reference_time(self):
        with self.assertRaisesRegex(ValueError, "include a timezone"):
            inspect_market_observation_quality(
                self.connection, "1HZ100V", "M1",
                now=datetime(2026, 12, 2, 12, 0),
            )

    def test_quality_diagnostic_rejects_unsupported_instrument_provider(self):
        with self.assertRaisesRegex(ValueError, "Deriv synthetic indices"):
            inspect_market_observation_quality(
                self.connection, "XAUUSD", "M1",
                now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
            )


if __name__ == "__main__":
    unittest.main()
