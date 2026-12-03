import unittest
from datetime import datetime, timezone

from app.instruments import calculate_fx_verified_stop_risk


class FxRiskCompositionFailClosedTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 10, 2, tzinfo=timezone.utc)

    def specifications(self):
        return {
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

    def fx_snapshot(self, **overrides):
        quote = {
            "provider": "ExampleFX",
            "pair": "USD/ZAR",
            "base_currency": "USD",
            "quote_currency": "ZAR",
            "bid": 18.49,
            "ask": 18.51,
            "observed_at": "2026-12-03T10:00:00Z",
            "source_reference": "fx-snapshot-001",
        }
        quote.update(overrides)
        return quote

    def calculate(self, specs=None, fx=None, expected_quote="USD"):
        return calculate_fx_verified_stop_risk(
            1.10000, 1.09990, 0.03,
            self.specifications() if specs is None else specs,
            "ExampleBroker", "XAUUSD", "ZAR", expected_quote,
            self.fx_snapshot() if fx is None else fx,
            "ExampleFX", now=self.now,
        )

    def test_wrong_fx_provider_blocks_combined_calculation_despite_embedded_broker_rate(self):
        with self.assertRaisesRegex(ValueError, "provider"):
            self.calculate(fx=self.fx_snapshot(provider="UnapprovedFX"))

    def test_reversed_fx_pair_blocks_combined_calculation(self):
        with self.assertRaisesRegex(ValueError, "base currency|conversion direction"):
            self.calculate(fx=self.fx_snapshot(
                pair="ZAR/USD", base_currency="ZAR", quote_currency="USD",
                bid=0.054, ask=0.055,
            ))

    def test_missing_fx_source_reference_blocks_combined_calculation(self):
        with self.assertRaisesRegex(ValueError, "source_reference"):
            self.calculate(fx=self.fx_snapshot(source_reference="  "))

    def test_broker_quote_currency_mismatch_blocks_before_fx_fallback(self):
        specs = self.specifications()
        specs["quote_currency"] = "EUR"
        with self.assertRaisesRegex(ValueError, "quote currency"):
            self.calculate(specs=specs, expected_quote="USD")


if __name__ == "__main__":
    unittest.main()
