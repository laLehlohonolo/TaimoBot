import unittest

from app.instruments import normalize_trade_volume


class TradeVolumeNormalizationBoundaryTests(unittest.TestCase):
    def specifications(self, **overrides):
        values = {
            "tick_size": 0.00001,
            "tick_value": 1.0,
            "contract_size": 100000,
            "minimum_volume": 0.01,
            "maximum_volume": 0.05,
            "volume_step": 0.01,
            "quote_to_account_rate": 18.5,
        }
        values.update(overrides)
        return values

    def test_exact_minimum_volume_is_accepted(self):
        self.assertEqual(
            normalize_trade_volume(0.01, self.specifications()), 0.01
        )

    def test_exact_maximum_volume_is_accepted(self):
        self.assertEqual(
            normalize_trade_volume(0.05, self.specifications()), 0.05
        )

    def test_off_grid_request_is_rounded_down_to_minimum_anchored_step(self):
        self.assertEqual(
            normalize_trade_volume(0.029, self.specifications()), 0.02
        )

    def test_request_below_minimum_is_rejected_not_rounded_up(self):
        with self.assertRaisesRegex(ValueError, "below the broker minimum"):
            normalize_trade_volume(0.009, self.specifications())

    def test_request_above_maximum_is_rejected_not_clipped(self):
        with self.assertRaisesRegex(ValueError, "exceeds the broker maximum"):
            normalize_trade_volume(0.051, self.specifications())

    def test_boolean_zero_negative_and_non_finite_requests_are_rejected(self):
        for requested in (True, False, 0, -0.01, float("nan"), float("inf")):
            with self.subTest(requested=requested):
                with self.assertRaises(ValueError):
                    normalize_trade_volume(requested, self.specifications())

    def test_invalid_volume_step_and_inverted_bounds_fail_closed(self):
        for overrides in (
            {"volume_step": 0},
            {"volume_step": -0.01},
            {"minimum_volume": 0.06, "maximum_volume": 0.05},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    normalize_trade_volume(0.02, self.specifications(**overrides))


if __name__ == "__main__":
    unittest.main()
