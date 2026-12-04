import unittest
from datetime import datetime, timezone

from app.instruments import validate_fx_conversion_snapshot


class FxPairSeparatorValidationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 4, 10, 2, tzinfo=timezone.utc)

    def snapshot(self, pair):
        return {
            "provider": "ExampleFX",
            "pair": pair,
            "base_currency": "USD",
            "quote_currency": "ZAR",
            "bid": 18.49,
            "ask": 18.51,
            "observed_at": "2026-12-04T10:00:00Z",
            "source_reference": "fx-pair-separator-001",
        }

    def validate(self, pair):
        return validate_fx_conversion_snapshot(
            self.snapshot(pair), "ExampleFX", "USD", "ZAR", now=self.now
        )

    def test_supported_pair_spellings_normalize_to_canonical_pair(self):
        for pair in ("USD/ZAR", "USD_ZAR", "USDZAR", "usd/zar", " usd_zar "):
            with self.subTest(pair=pair):
                result = self.validate(pair)
                self.assertEqual(result["pair"], "USD/ZAR")

    def test_repeated_or_mixed_separators_are_rejected(self):
        for pair in ("USD//ZAR", "USD__ZAR", "USD/_ZAR", "USD_/ZAR", "USD///ZAR"):
            with self.subTest(pair=pair):
                with self.assertRaisesRegex(ValueError, "pair"):
                    self.validate(pair)

    def test_separators_inside_currency_codes_are_rejected(self):
        for pair in ("US/D/ZAR", "USD/ZA/R", "US_D/ZAR", "USD/ZA_R"):
            with self.subTest(pair=pair):
                with self.assertRaisesRegex(ValueError, "pair"):
                    self.validate(pair)


if __name__ == "__main__":
    unittest.main()
