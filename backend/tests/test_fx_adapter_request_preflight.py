"""Tests for FX adapter request preflight."""
import unittest
from datetime import datetime, timezone

from app.fx_market_data import load_validated_fx_quote


class FakeFXAdapter:
    provider_name = "TestFX"

    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.requested_pair = None

    def get_quote(self, pair):
        self.requested_pair = pair
        return self.snapshot


class FXAdapterRequestPreflightTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)
        self.snapshot = {
            "provider": "TestFX", "pair": "USD/ZAR",
            "base_currency": "USD", "quote_currency": "ZAR",
            "bid": "18.49", "ask": "18.51",
            "observed_at": "2026-11-23T09:59:30+00:00",
            "source_reference": "fixture://usd-zar/quote-001",
        }

    def test_invalid_currency_codes_fail_before_provider_request(self):
        cases = (
            ("US", "ZAR"), ("USDD", "ZAR"), ("USD", "ZA1"),
            ("USD", "USD"), (None, "ZAR"), ("USD", None),
        )
        for from_code, to_code in cases:
            adapter = FakeFXAdapter(self.snapshot)
            with self.subTest(from_code=from_code, to_code=to_code):
                with self.assertRaisesRegex(ValueError, "currencies"):
                    load_validated_fx_quote(
                        adapter, "TestFX", from_code, to_code, now=self.now
                    )
                self.assertIsNone(adapter.requested_pair)

    def test_valid_normalized_codes_are_passed_to_provider(self):
        adapter = FakeFXAdapter(self.snapshot)
        result = load_validated_fx_quote(
            adapter, "TestFX", " usd ", "zar", now=self.now
        )
        self.assertEqual(adapter.requested_pair, "USD/ZAR")
        self.assertEqual(result["conversion_side"], "ASK")
        self.assertEqual(result["conversion_rate"], 18.51)


if __name__ == "__main__":
    unittest.main()
