import unittest
from datetime import datetime, timezone

from app.instruments import validate_fx_conversion_snapshot


class FxConversionQuoteValidationBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 10, 2, tzinfo=timezone.utc)

    def snapshot(self, **overrides):
        values = {
            "provider": "ExampleFX",
            "pair": "USD/ZAR",
            "base_currency": "USD",
            "quote_currency": "ZAR",
            "bid": 18.49,
            "ask": 18.51,
            "observed_at": "2026-12-03T10:00:00Z",
            "source_reference": "fx-snapshot-001",
        }
        values.update(overrides)
        return values

    def validate(self, snapshot=None, **kwargs):
        return validate_fx_conversion_snapshot(
            self.snapshot() if snapshot is None else snapshot,
            "ExampleFX", "USD", "ZAR", now=self.now, **kwargs
        )

    def test_non_object_quote_snapshots_are_rejected(self):
        for value in (None, [], (), "quote", 18.51):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "object"):
                    validate_fx_conversion_snapshot(
                        value, "ExampleFX", "USD", "ZAR", now=self.now
                    )

    def test_each_required_quote_field_must_be_present(self):
        required = (
            "provider", "pair", "base_currency", "quote_currency",
            "bid", "ask", "observed_at", "source_reference",
        )
        for field in required:
            quote = self.snapshot()
            del quote[field]
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, field):
                    self.validate(snapshot=quote)

    def test_identity_pair_and_currency_direction_must_match(self):
        cases = (
            ({"provider": "OtherFX"}, "provider"),
            ({"base_currency": "EUR"}, "base currency"),
            ({"quote_currency": "EUR"}, "quote currency"),
            ({"pair": "ZAR/USD"}, "pair"),
        )
        for overrides, message in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaisesRegex(ValueError, message):
                    self.validate(snapshot=self.snapshot(**overrides))

    def test_currency_codes_must_be_distinct_three_letter_codes(self):
        for source, target in (("US", "ZAR"), ("USDD", "ZAR"), ("USD", "ZA1"), ("USD", "USD")):
            with self.subTest(source=source, target=target):
                with self.assertRaisesRegex(ValueError, "three-letter|different"):
                    validate_fx_conversion_snapshot(
                        self.snapshot(), "ExampleFX", source, target, now=self.now
                    )

    def test_bid_and_ask_must_be_finite_positive_numbers(self):
        for field in ("bid", "ask"):
            for invalid in (True, False, 0, -1, float("nan"), float("inf"), float("-inf"), "not-a-number"):
                with self.subTest(field=field, invalid=invalid):
                    with self.assertRaisesRegex(ValueError, "bid and ask"):
                        self.validate(snapshot=self.snapshot(**{field: invalid}))

    def test_ask_cannot_be_below_bid(self):
        with self.assertRaisesRegex(ValueError, "ask cannot be below"):
            self.validate(snapshot=self.snapshot(bid=18.52, ask=18.51))

    def test_quote_age_limit_must_be_finite_and_positive(self):
        for invalid in (True, False, 0, -1, float("nan"), float("inf"), "invalid"):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "max_age_seconds"):
                    self.validate(max_age_seconds=invalid)

    def test_now_must_be_timezone_aware(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            validate_fx_conversion_snapshot(
                self.snapshot(), "ExampleFX", "USD", "ZAR",
                now=datetime(2026, 12, 3, 10, 2)
            )

    def test_quote_timestamp_must_be_aware_valid_and_not_future_dated(self):
        for timestamp, message in (
            ("not-a-date", "ISO-8601"),
            ("2026-12-03T10:00:00", "timezone"),
            ("2026-12-03T10:02:01Z", "future"),
        ):
            with self.subTest(timestamp=timestamp):
                with self.assertRaisesRegex(ValueError, message):
                    self.validate(snapshot=self.snapshot(observed_at=timestamp))

    def test_pair_normalization_and_conservative_ask_conversion_are_explicit(self):
        quote = self.snapshot(
            provider=" ExampleFX ", pair="usd_zar",
            base_currency="usd", quote_currency="zar",
            source_reference=" fx-snapshot-001 "
        )
        result = self.validate(snapshot=quote)
        self.assertEqual(result["pair"], "USD/ZAR")
        self.assertEqual(result["from_currency"], "USD")
        self.assertEqual(result["to_currency"], "ZAR")
        self.assertEqual(result["conversion_rate"], 18.51)
        self.assertEqual(result["conversion_side"], "ASK")
        self.assertEqual(result["mode"], "fx_conversion_validation_only")
        self.assertNotIn("authenticated", result)
        self.assertNotIn("approved", result)


if __name__ == "__main__":
    unittest.main()
