import unittest
from datetime import datetime, timezone

from app.instruments import calculate_fx_verified_stop_risk


class FxRiskConversionBindingTests(unittest.TestCase):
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

    def fx_snapshot(self, bid=18.49, ask=18.51):
        return {
            "provider": "ExampleFX",
            "pair": "USD/ZAR",
            "base_currency": "USD",
            "quote_currency": "ZAR",
            "bid": bid,
            "ask": ask,
            "observed_at": "2026-12-03T10:00:00Z",
            "source_reference": "fx-snapshot-001",
        }

    def calculate(self, specifications=None, fx=None):
        return calculate_fx_verified_stop_risk(
            1.10000, 1.09990, 0.03,
            self.specifications() if specifications is None else specifications,
            "ExampleBroker", "XAUUSD", "ZAR", "USD",
            self.fx_snapshot() if fx is None else fx,
            "ExampleFX", now=self.now,
        )

    def test_monetary_risk_uses_fx_ask_instead_of_broker_embedded_rate(self):
        result = self.calculate()
        self.assertAlmostEqual(result["quote_to_account_rate"], 18.51)
        self.assertAlmostEqual(result["monetary_risk"], 5.553)

    def test_changing_broker_embedded_conversion_rate_does_not_change_fx_verified_risk(self):
        first_specs = self.specifications()
        second_specs = self.specifications()
        first_specs["quote_to_account_rate"] = 1.0
        second_specs["quote_to_account_rate"] = 250.0
        first = self.calculate(specifications=first_specs)
        second = self.calculate(specifications=second_specs)
        self.assertAlmostEqual(first["monetary_risk"], second["monetary_risk"])
        self.assertAlmostEqual(second["quote_to_account_rate"], 18.51)

    def test_conversion_uses_ask_not_bid(self):
        result = self.calculate(fx=self.fx_snapshot(bid=18.40, ask=18.60))
        self.assertEqual(result["fx_conversion"]["conversion_side"], "ASK")
        self.assertAlmostEqual(result["quote_to_account_rate"], 18.60)
        self.assertAlmostEqual(result["monetary_risk"], 5.58)

    def test_increasing_fx_ask_increases_account_currency_risk_proportionally(self):
        lower = self.calculate(fx=self.fx_snapshot(bid=17.90, ask=18.00))
        higher = self.calculate(fx=self.fx_snapshot(ask=20.00))
        self.assertAlmostEqual(higher["monetary_risk"] / lower["monetary_risk"], 20.0 / 18.0)


if __name__ == "__main__":
    unittest.main()
