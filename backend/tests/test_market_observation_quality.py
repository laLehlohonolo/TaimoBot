import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from app.database import ensure_market_observation_schema
from app.market_observation_store import (
    inspect_market_observation_quality,
    inspect_market_observation_coverage,
    list_market_observations,
    save_market_observation,
)


class MarketObservationQualityRegressionTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        ensure_market_observation_schema(self.connection)

    def tearDown(self):
        self.connection.close()

    def add_candle(self, timestamp, source="deriv", timeframe="M1", symbol="1HZ100V"):
        save_market_observation(
            self.connection,
            {
                "symbol": symbol,
                "timeframe": timeframe,
                "timestamp": timestamp,
                "open": 100,
                "high": 102,
                "low": 99,
                "close": 101,
                "volume": 0,
                "source": source,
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

    def test_gap_diagnostics_count_all_gaps_but_cap_returned_examples(self):
        start = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
        # A two-minute cadence creates one missing M1 candle in each interval.
        for index in range(53):
            self.add_candle((start + timedelta(minutes=2 * index)).isoformat())
        checked_at = start + timedelta(minutes=104, seconds=30)
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1", now=checked_at,
        )
        self.assertEqual(report["status"], "GAPS_DETECTED")
        self.assertEqual(report["missing_interval_count"], 52)
        self.assertEqual(report["missing_candle_count"], 52)
        self.assertEqual(len(report["missing_intervals"]), 50)
        self.assertFalse(report["stale"])
        self.assertFalse(report["execution_eligible"])

    def test_unaligned_boundary_does_not_create_inferred_gap_counts(self):
        self.add_candle("2026-12-02T11:57:00+00:00")
        self.add_candle("2026-12-02T11:58:30+00:00")
        self.add_candle("2026-12-02T12:00:00+00:00")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, 30, tzinfo=timezone.utc),
        )
        self.assertEqual(report["status"], "INVALID_CADENCE")
        self.assertEqual(report["unaligned_observation_count"], 1)
        self.assertEqual(report["missing_interval_count"], 0)
        self.assertEqual(report["missing_candle_count"], 0)
        self.assertTrue(report["stale"])

    def test_quality_diagnostics_are_scoped_to_deriv_source(self):
        self.add_candle("2026-12-02T11:58:00+00:00")
        self.add_candle("2026-12-02T11:59:00+00:00")
        self.add_candle("2026-12-02T11:50:00+00:00", source="manual-import")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["observation_count"], 2)
        self.assertEqual(report["latest_timestamp"], "2026-12-02T11:59:00+00:00")
        self.assertEqual(report["status"], "FRESH")


    def test_freshness_is_allowed_at_exact_staleness_threshold(self):
        self.add_candle("2026-12-02T11:58:00+00:00")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["age_seconds"], report["stale_after_seconds"])
        self.assertEqual(report["status"], "FRESH")
        self.assertFalse(report["stale"])

    def test_freshness_becomes_stale_immediately_after_threshold(self):
        self.add_candle("2026-12-02T11:58:00+00:00")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, 0, 1, tzinfo=timezone.utc),
        )
        self.assertGreater(report["age_seconds"], report["stale_after_seconds"])
        self.assertEqual(report["status"], "STALE")
        self.assertTrue(report["stale"])

    def test_m5_freshness_uses_five_minute_cadence_and_staleness_window(self):
        self.add_candle("2026-12-02T11:50:00+00:00", timeframe="M5")
        self.add_candle("2026-12-02T11:55:00+00:00", timeframe="M5")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M5",
            now=datetime(2026, 12, 2, 12, 0, 30, tzinfo=timezone.utc),
        )
        self.assertEqual(report["status"], "FRESH")
        self.assertEqual(report["stale_after_seconds"], 600)
        self.assertEqual(report["missing_candle_count"], 0)
        self.assertFalse(report["execution_eligible"])


    def test_quality_diagnostics_are_isolated_by_requested_timeframe(self):
        self.add_candle("2026-12-02T11:50:00+00:00", timeframe="M5")
        self.add_candle("2026-12-02T11:58:00+00:00", timeframe="M1")
        self.add_candle("2026-12-02T11:59:00+00:00", timeframe="M1")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["observation_count"], 2)
        self.assertEqual(report["latest_timestamp"], "2026-12-02T11:59:00+00:00")
        self.assertEqual(report["status"], "FRESH")
        self.assertFalse(report["execution_eligible"])

    def test_quality_diagnostics_do_not_treat_other_timeframe_future_data_as_current_series(self):
        self.add_candle("2026-12-02T12:05:00+00:00", timeframe="M5")
        self.add_candle("2026-12-02T11:59:00+00:00", timeframe="M1")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["observation_count"], 1)
        self.assertFalse(report["future_data"])
        self.assertEqual(report["status"], "FRESH")
        self.assertFalse(report["execution_eligible"])


    def test_quality_diagnostics_are_isolated_by_requested_symbol(self):
        self.add_candle("2026-12-02T11:58:00+00:00", symbol="1HZ100V")
        self.add_candle("2026-12-02T11:59:00+00:00", symbol="1HZ100V")
        self.add_candle("2026-12-02T11:40:00+00:00", symbol="R_100")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["symbol"], "1HZ100V")
        self.assertEqual(report["observation_count"], 2)
        self.assertEqual(report["latest_timestamp"], "2026-12-02T11:59:00+00:00")
        self.assertEqual(report["status"], "FRESH")
        self.assertFalse(report["execution_eligible"])

    def test_future_data_for_another_symbol_does_not_contaminate_requested_series(self):
        self.add_candle("2026-12-02T12:05:00+00:00", symbol="R_100")
        self.add_candle("2026-12-02T11:59:00+00:00", symbol="1HZ100V")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["observation_count"], 1)
        self.assertFalse(report["future_data"])
        self.assertEqual(report["status"], "FRESH")
        self.assertFalse(report["execution_eligible"])


    def test_quality_diagnostics_apply_source_symbol_and_timeframe_filters_together(self):
        self.add_candle("2026-12-02T11:58:00+00:00", symbol="1HZ100V", timeframe="M1", source="deriv")
        self.add_candle("2026-12-02T11:59:00+00:00", symbol="1HZ100V", timeframe="M1", source="deriv")
        self.add_candle("2026-12-02T12:05:00+00:00", symbol="R_100", timeframe="M1", source="deriv")
        self.add_candle("2026-12-02T12:10:00+00:00", symbol="1HZ100V", timeframe="M5", source="deriv")
        self.add_candle("2026-12-02T12:15:00+00:00", symbol="1HZ100V", timeframe="M1", source="manual-import")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["observation_count"], 2)
        self.assertEqual(report["latest_timestamp"], "2026-12-02T11:59:00+00:00")
        self.assertEqual(report["status"], "FRESH")
        self.assertFalse(report["future_data"])
        self.assertFalse(report["execution_eligible"])

    def test_future_observation_in_requested_series_blocks_otherwise_fresh_series(self):
        self.add_candle("2026-12-02T11:59:00+00:00")
        self.add_candle("2026-12-02T12:02:00+00:00")
        report = inspect_market_observation_quality(
            self.connection, "1HZ100V", "M1",
            now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(report["observation_count"], 2)
        self.assertEqual(report["latest_timestamp"], "2026-12-02T12:02:00+00:00")
        self.assertEqual(report["status"], "FUTURE_DATA")
        self.assertTrue(report["stale"])
        self.assertTrue(report["future_data"])
        self.assertEqual(report["future_observation_count"], 1)
        self.assertEqual(report["future_by_seconds"], 120)
        self.assertFalse(report["execution_eligible"])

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


    def test_equivalent_timezone_offsets_are_canonicalized_to_one_observation(self):
        first = save_market_observation(
            self.connection,
            {
                "symbol": "1HZ100V",
                "timeframe": "M1",
                "timestamp": "2026-12-02T12:00:00+02:00",
                "open": 100,
                "high": 102,
                "low": 99,
                "close": 101,
                "volume": 0,
                "source": "deriv",
            },
        )
        duplicate = save_market_observation(
            self.connection,
            {
                "symbol": "1HZ100V",
                "timeframe": "M1",
                "timestamp": "2026-12-02T10:00:00Z",
                "open": 100,
                "high": 102,
                "low": 99,
                "close": 101,
                "volume": 0,
                "source": "deriv",
            },
        )
        self.assertTrue(first["inserted"])
        self.assertFalse(duplicate["inserted"])
        self.assertEqual(first["timestamp"], "2026-12-02T10:00:00+00:00")
        self.assertEqual(duplicate["timestamp"], "2026-12-02T10:00:00+00:00")
        count = self.connection.execute(
            "SELECT COUNT(*) FROM market_observations"
        ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_duplicate_observation_does_not_overwrite_original_candle(self):
        first = {
            "symbol": "1HZ100V",
            "timeframe": "M1",
            "timestamp": "2026-12-02T10:00:00Z",
            "open": 100,
            "high": 102,
            "low": 99,
            "close": 101,
            "volume": 0,
            "source": "deriv",
        }
        second = {**first, "open": 110, "high": 112, "low": 109, "close": 111}
        self.assertTrue(save_market_observation(self.connection, first)["inserted"])
        self.assertFalse(save_market_observation(self.connection, second)["inserted"])
        stored = self.connection.execute(
            "SELECT open, high, low, close FROM market_observations"
        ).fetchone()
        self.assertEqual(tuple(stored), (100.0, 102.0, 99.0, 101.0))

    def test_market_observation_history_rejects_update_and_delete(self):
        self.add_candle("2026-12-02T10:00:00Z")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.connection.execute(
                "UPDATE market_observations SET close = 105"
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.connection.execute("DELETE FROM market_observations")
        count = self.connection.execute(
            "SELECT COUNT(*) FROM market_observations"
        ).fetchone()[0]
        self.assertEqual(count, 1)


    def test_duplicate_identity_is_source_scoped_and_source_whitespace_is_normalized(self):
        base = {
            "symbol": "1HZ100V",
            "timeframe": "M1",
            "timestamp": "2026-12-02T10:00:00Z",
            "open": 100,
            "high": 102,
            "low": 99,
            "close": 101,
            "volume": 0,
            "source": "deriv",
        }
        first = save_market_observation(self.connection, base)
        same_source_with_whitespace = save_market_observation(
            self.connection, {**base, "source": "  deriv  "}
        )
        independent_source = save_market_observation(
            self.connection, {**base, "source": "secondary-feed"}
        )

        self.assertTrue(first["inserted"])
        self.assertFalse(same_source_with_whitespace["inserted"])
        self.assertTrue(independent_source["inserted"])
        rows = self.connection.execute(
            "SELECT source FROM market_observations ORDER BY source"
        ).fetchall()
        self.assertEqual([row["source"] for row in rows], ["deriv", "secondary-feed"])


    def test_history_is_newest_first_and_filters_symbol_and_timeframe_together(self):
        self.add_candle("2026-12-02T11:58:00Z", symbol="1HZ100V", timeframe="M1")
        self.add_candle("2026-12-02T11:59:00Z", symbol="1HZ100V", timeframe="M1")
        self.add_candle("2026-12-02T11:55:00Z", symbol="1HZ100V", timeframe="M5")
        self.add_candle("2026-12-02T11:57:00Z", symbol="R_100", timeframe="M1")

        rows = list_market_observations(
            self.connection, symbol="1HZ100V", timeframe="M1", limit=10
        )
        self.assertEqual(
            [row["timestamp"] for row in rows],
            ["2026-12-02T11:59:00+00:00", "2026-12-02T11:58:00+00:00"],
        )
        self.assertTrue(all(row["symbol"] == "1HZ100V" for row in rows))
        self.assertTrue(all(row["timeframe"] == "M1" for row in rows))
        self.assertTrue(all(row["execution_eligible"] is False for row in rows))

    def test_history_limit_accepts_one_and_one_thousand(self):
        self.add_candle("2026-12-02T11:58:00Z")
        self.add_candle("2026-12-02T11:59:00Z")
        self.assertEqual(len(list_market_observations(self.connection, limit=1)), 1)
        self.assertEqual(len(list_market_observations(self.connection, limit=1000)), 2)

    def test_history_rejects_limits_outside_range_and_boolean_values(self):
        for limit in (0, -1, 1001, True, False, 1.5, "10", None):
            with self.subTest(limit=limit):
                with self.assertRaisesRegex(ValueError, "integer between 1 and 1000"):
                    list_market_observations(self.connection, limit=limit)

    def test_coverage_reports_single_observation_as_insufficient_span(self):
        self.add_candle("2026-12-02T11:59:00Z", source="deriv")
        report = inspect_market_observation_coverage(
            self.connection, "1HZ100V", "M1"
        )
        self.assertEqual(report["source_count"], 1)
        source_report = report["sources"][0]
        self.assertEqual(source_report["coverage_status"], "INSUFFICIENT_SPAN")
        self.assertIsNone(source_report["expected_candle_count"])
        self.assertIsNone(source_report["coverage_percent"])
        self.assertFalse(source_report["provenance_verified"])
        self.assertFalse(source_report["eligible_for_backtest"])
        self.assertFalse(source_report["execution_eligible"])
        self.assertTrue(report["read_only"])
        self.assertFalse(report["signals_generated"])
        self.assertFalse(report["execution_triggered"])

    def test_coverage_isolated_per_source_and_source_filter_is_normalized(self):
        self.add_candle("2026-12-02T11:58:00Z", source="deriv")
        self.add_candle("2026-12-02T12:00:00Z", source="deriv")
        self.add_candle("2026-12-02T11:59:00Z", source="secondary-feed")
        report = inspect_market_observation_coverage(
            self.connection, "1HZ100V", "M1"
        )
        self.assertEqual(report["source_count"], 2)
        by_source = {item["source"]: item for item in report["sources"]}
        self.assertEqual(by_source["deriv"]["coverage_status"], "MEASURABLE")
        self.assertEqual(by_source["deriv"]["expected_candle_count"], 3)
        self.assertEqual(by_source["deriv"]["missing_candle_count"], 1)
        self.assertEqual(by_source["deriv"]["coverage_percent"], 66.67)
        self.assertEqual(by_source["secondary-feed"]["coverage_status"], "INSUFFICIENT_SPAN")

        filtered = inspect_market_observation_coverage(
            self.connection, "1HZ100V", "M1", source="  deriv  "
        )
        self.assertEqual(filtered["source_filter"], "deriv")
        self.assertEqual(filtered["source_count"], 1)
        self.assertEqual(filtered["sources"][0]["source"], "deriv")

    def test_coverage_rejects_blank_or_oversized_source_filter(self):
        for source in ("", "  ", "x" * 121, None):
            if source is None:
                continue
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError, "source must contain"):
                    inspect_market_observation_coverage(
                        self.connection, "1HZ100V", "M1", source=source
                    )


if __name__ == "__main__":
    unittest.main()
