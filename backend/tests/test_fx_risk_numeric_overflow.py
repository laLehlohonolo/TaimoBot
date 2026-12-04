import math
import unittest
from datetime import datetime, timezone

from app.instruments import calculate_fx_verified_stop_risk


class FxRiskNumericOverflowTests(unittest.TestCase):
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

    def calculate(self, specs=None, fx=None):
        return calculate_fx_verified_stop_risk(
            1.10000, 1.09990, 0.03,
            self.specifications() if specs is None else specs,
            "ExampleBroker", "XAUUSD", "ZAR", "USD",
            self.fx_snapshot() if fx is None else fx,
            "ExampleFX", now=self.now,
        )

    def test_normal_calculation_returns_finite_monetary_risk(self):
        result = self.calculate()
        self.assertTrue(math.isfinite(result["monetary_risk"]))
        self.assertAlmostEqual(result["monetary_risk"], 5.553)

    def test_extreme_but_supported_finite_risk_remains_finite(self):
        result = self.calculate(specs=self.specifications(tick_value=1e300))
        self.assertTrue(math.isfinite(result["monetary_risk"]))
        self.assertGreater(result["monetary_risk"], 1e299)

    def test_decimal_finite_risk_that_overflows_float_is_rejected(self):
        specs = self.specifications(tick_value=1e308)
        with self.assertRaisesRegex(ValueError, "outside the supported range"):
            self.calculate(specs=specs)

    def test_large_finite_fx_conversion_that_overflows_result_is_rejected(self):
        fx = self.fx_snapshot(bid=1e308, ask=1e308)
        specs = self.specifications(tick_value=1e10)
        with self.assertRaisesRegex(ValueError, "outside the supported range"):
            self.calculate(specs=specs, fx=fx)


if __name__ == "__main__":
    unittest.main()
