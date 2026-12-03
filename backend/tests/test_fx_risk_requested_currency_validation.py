import unittest
from datetime import datetime, timezone

from app.instruments import calculate_fx_verified_stop_risk


class FxRiskRequestedCurrencyValidationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 10, 2, tzinfo=timezone.utc)

    def specifications(self, **overrides):
        values = {
            "tick_size": 0.00001,
            "tick_value": 1.0,
            "contract_size": 100000,
            "minimum_volume": 0.01,
            "maximum_volume": 100.0,
            "volume_step": 0.01,
            "quote_to_account_rate": 999.0,
            "tick_value_basis": "QUOTE_CURRENCY_PER_TICK_PER_LOT",
            "quote_currency": "USD",
            "account_currency": "ZAR",
            "broker": "ExampleBroker",
            "symbol": "XAUUSD",
            "specification_source": "official_contract_metadata",
            "source_reference": "contract-snapshot-001",
            "observed_at": "2026-12-03T10:00:00Z",
        }
        values.update(overrides)
        return values

    def fx_snapshot(self, **overrides):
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

    def calculate(
        self,
        specs=None,
        fx=None,
        account_currency="ZAR",
        expected_quote_currency="USD",
    ):
        return calculate_fx_verified_stop_risk(
            1.10000, 1.09990, 0.03,
            self.specifications() if specs is None else specs,
            "ExampleBroker", "XAUUSD", account_currency,
            expected_quote_currency,
            self.fx_snapshot() if fx is None else fx,
            "ExampleFX", now=self.now,
        )

    def test_requested_account_currency_must_be_three_letters(self):
        specs = self.specifications(account_currency="ZA")
        with self.assertRaisesRegex(ValueError, "three-letter codes"):
            self.calculate(specs=specs, account_currency="ZA")

    def test_requested_quote_currency_must_be_three_letters(self):
        specs = self.specifications(quote_currency="US")
        with self.assertRaisesRegex(ValueError, "three-letter codes"):
            self.calculate(specs=specs, expected_quote_currency="US")

    def test_same_quote_and_account_currency_is_rejected_as_non_conversion(self):
        specs = self.specifications(account_currency="USD")
        fx = self.fx_snapshot(
            pair="USD/USD",
            base_currency="USD",
            quote_currency="USD",
        )
        with self.assertRaisesRegex(ValueError, "must be different"):
            self.calculate(specs=specs, fx=fx, account_currency="USD")


if __name__ == "__main__":
    unittest.main()
