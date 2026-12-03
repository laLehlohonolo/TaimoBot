import unittest

from app.instruments import calculate_monetary_stop_risk


class MonetaryStopRiskBoundaryTests(unittest.TestCase):
    def specifications(self, **overrides):
        values = {
            "tick_size": 0.0001,
            "tick_value": 2.0,
            "contract_size": 100000,
            "minimum_volume": 0.01,
            "maximum_volume": 1.0,
            "volume_step": 0.01,
            "quote_to_account_rate": 18.5,
            "tick_value_basis": "QUOTE_CURRENCY_PER_TICK_PER_LOT",
            "quote_currency": "USD",
            "account_currency": "ZAR",
        }
        values.update(overrides)
        return values

    def calculate(self, entry=1.1000, stop=1.0997, volume=0.02, specs=None):
        return calculate_monetary_stop_risk(
            entry, stop, volume, self.specifications() if specs is None else specs
        )

    def test_exact_tick_distance_produces_expected_account_currency_risk(self):
        result = self.calculate()
        self.assertEqual(result["tick_count"], 3)
        self.assertEqual(result["normalized_volume"], 0.02)
        self.assertAlmostEqual(result["monetary_risk"], 2.22)
        self.assertEqual(result["mode"], "calculation_only")
        self.assertNotIn("approved", result)

    def test_long_and_short_stop_directions_have_equal_absolute_risk(self):
        long_result = self.calculate(entry=1.1000, stop=1.0997)
        short_result = self.calculate(entry=1.0997, stop=1.1000)
        self.assertAlmostEqual(
            long_result["monetary_risk"], short_result["monetary_risk"]
        )

    def test_risk_scales_linearly_with_normalized_volume(self):
        smaller = self.calculate(volume=0.02)
        larger = self.calculate(volume=0.04)
        self.assertAlmostEqual(
            larger["monetary_risk"], smaller["monetary_risk"] * 2
        )

    def test_off_grid_volume_is_rounded_down_before_risk_is_calculated(self):
        result = self.calculate(volume=0.029)
        self.assertEqual(result["normalized_volume"], 0.02)
        self.assertAlmostEqual(result["monetary_risk"], 2.22)

    def test_unsupported_tick_value_basis_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "tick_value_basis"):
            self.calculate(specs=self.specifications(
                tick_value_basis="ACCOUNT_CURRENCY_PER_POINT"
            ))

    def test_stop_distance_must_be_an_exact_tick_multiple(self):
        with self.assertRaisesRegex(ValueError, "exact multiple"):
            self.calculate(entry=1.1000, stop=1.09975)

    def test_equal_nonpositive_and_non_finite_prices_are_rejected(self):
        for entry, stop in (
            (1.1, 1.1),
            (0, 1.0997),
            (1.1, 0),
            (float("nan"), 1.0997),
            (1.1, float("inf")),
        ):
            with self.subTest(entry=entry, stop=stop):
                with self.assertRaises(ValueError):
                    self.calculate(entry=entry, stop=stop)

    def test_missing_quote_or_account_currency_is_rejected(self):
        for field in ("quote_currency", "account_currency"):
            specs = self.specifications()
            del specs[field]
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, field):
                    self.calculate(specs=specs)


if __name__ == "__main__":
    unittest.main()
