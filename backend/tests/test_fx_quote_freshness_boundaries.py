import unittest
from datetime import datetime, timedelta, timezone

from app.instruments import validate_fx_conversion_snapshot


class FxQuoteFreshnessBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 10, 2, tzinfo=timezone.utc)
        self.snapshot = {
            "provider": "ExampleFX",
            "pair": "USD/ZAR",
            "base_currency": "USD",
            "quote_currency": "ZAR",
            "bid": 18.49,
            "ask": 18.51,
            "observed_at": "2026-12-03T09:57:00Z",
            "source_reference": "fx-freshness-001",
        }

    def validate(self, observed_at, now=None, max_age_seconds=300):
        quote = {**self.snapshot, "observed_at": observed_at}
        return validate_fx_conversion_snapshot(
            quote, "ExampleFX", "USD", "ZAR",
            now=self.now if now is None else now,
            max_age_seconds=max_age_seconds,
        )

    def test_quote_exactly_at_maximum_age_is_accepted(self):
        result = self.validate("2026-12-03T09:57:00Z")
        self.assertTrue(result["validated"])
        self.assertEqual(result["age_seconds"], 300)
        self.assertEqual(result["max_age_seconds"], 300)

    def test_quote_just_beyond_maximum_age_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "stale"):
            self.validate("2026-12-03T09:56:59.999Z")

    def test_quote_inside_maximum_age_is_accepted(self):
        result = self.validate("2026-12-03T09:57:00.001Z")
        self.assertAlmostEqual(result["age_seconds"], 299.999, places=6)

    def test_timezone_offset_is_normalized_before_age_comparison(self):
        # 11:57 at UTC+02:00 is exactly 09:57 UTC.
        result = self.validate("2026-12-03T11:57:00+02:00")
        self.assertEqual(result["age_seconds"], 300)
        self.assertEqual(result["observed_at"], "2026-12-03T09:57:00+00:00")

    def test_now_timezone_offset_does_not_change_elapsed_age(self):
        offset_now = self.now.astimezone(timezone(timedelta(hours=2)))
        result = self.validate("2026-12-03T09:57:00Z", now=offset_now)
        self.assertEqual(result["age_seconds"], 300)

    def test_subsecond_future_quote_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "future"):
            self.validate("2026-12-03T10:02:00.001Z")

    def test_custom_fractional_age_limit_is_enforced(self):
        result = self.validate(
            "2026-12-03T10:01:59.500Z", max_age_seconds=0.5
        )
        self.assertEqual(result["age_seconds"], 0.5)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.validate(
                "2026-12-03T10:01:59.499Z", max_age_seconds=0.5
            )


if __name__ == "__main__":
    unittest.main()
