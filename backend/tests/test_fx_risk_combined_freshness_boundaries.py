import unittest
from datetime import datetime, timezone

from app.instruments import calculate_fx_verified_stop_risk


class FxRiskCombinedFreshnessBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 10, 2, tzinfo=timezone.utc)

    def broker_specs(self, observed_at="2026-12-03T10:00:00Z"):
        return {
            "tick_size": 0.00001,
            "tick_value": 1.0,
            "contract_size": 100000,
            "minimum_volume": 0.01,
            "maximum_volume": 100.0,
            "volume_step": 0.01,
            "quote_to_account_rate": 1.0,
            "tick_value_basis": "QUOTE_CURRENCY_PER_TICK_PER_LOT",
            "quote_currency": "USD",
            "account_currency": "ZAR",
            "broker": "ExampleBroker",
            "symbol": "XAUUSD",
            "specification_source": "official_contract_metadata",
            "source_reference": "contract-snapshot-001",
            "observed_at": observed_at,
        }

    def fx_snapshot(self, observed_at="2026-12-03T10:00:00Z"):
        return {
            "provider": "ExampleFX",
            "pair": "USD/ZAR",
            "base_currency": "USD",
            "quote_currency": "ZAR",
            "bid": 18.49,
            "ask": 18.51,
            "observed_at": observed_at,
            "source_reference": "fx-snapshot-001",
        }

    def calculate(self, specs=None, fx=None, max_age_seconds=300):
        return calculate_fx_verified_stop_risk(
            1.10000, 1.09990, 0.03,
            self.broker_specs() if specs is None else specs,
            "ExampleBroker", "XAUUSD", "ZAR", "USD",
            self.fx_snapshot() if fx is None else fx,
            "ExampleFX", now=self.now,
            max_age_seconds=max_age_seconds,
        )

    def test_broker_and_fx_quotes_at_exact_age_limit_are_accepted(self):
        result = self.calculate(
            specs=self.broker_specs("2026-12-03T09:57:00Z"),
            fx=self.fx_snapshot("2026-12-03T09:57:00Z"),
        )
        self.assertEqual(result["broker_provenance"]["age_seconds"], 300)
        self.assertEqual(result["fx_conversion"]["age_seconds"], 300)
        self.assertEqual(result["mode"], "independently_fx_validated_calculation_only")

    def test_fx_quote_just_beyond_age_limit_blocks_combined_calculation(self):
        with self.assertRaisesRegex(ValueError, "FX quote is stale"):
            self.calculate(fx=self.fx_snapshot("2026-12-03T09:56:59.999Z"))

    def test_broker_specification_just_beyond_age_limit_blocks_calculation(self):
        with self.assertRaisesRegex(ValueError, "Broker specifications are stale"):
            self.calculate(specs=self.broker_specs("2026-12-03T09:56:59.999Z"))

    def test_fresh_fx_does_not_override_stale_broker_specification(self):
        with self.assertRaisesRegex(ValueError, "Broker specifications are stale"):
            self.calculate(
                specs=self.broker_specs("2026-12-03T09:56:59Z"),
                fx=self.fx_snapshot("2026-12-03T10:01:59Z"),
            )

    def test_fresh_broker_specification_does_not_override_stale_fx_quote(self):
        with self.assertRaisesRegex(ValueError, "FX quote is stale"):
            self.calculate(
                specs=self.broker_specs("2026-12-03T10:01:59Z"),
                fx=self.fx_snapshot("2026-12-03T09:56:59Z"),
            )

    def test_custom_fractional_age_limit_applies_to_both_sources(self):
        result = self.calculate(
            specs=self.broker_specs("2026-12-03T10:01:59.500Z"),
            fx=self.fx_snapshot("2026-12-03T10:01:59.500Z"),
            max_age_seconds=0.5,
        )
        self.assertEqual(result["broker_provenance"]["age_seconds"], 0.5)
        self.assertEqual(result["fx_conversion"]["age_seconds"], 0.5)

    def test_offset_equivalent_timestamps_have_matching_ages(self):
        result = self.calculate(
            specs=self.broker_specs("2026-12-03T11:57:00+02:00"),
            fx=self.fx_snapshot("2026-12-03T11:57:00+02:00"),
        )
        self.assertEqual(result["broker_provenance"]["age_seconds"], 300)
        self.assertEqual(result["fx_conversion"]["age_seconds"], 300)

    def test_combined_calculation_does_not_mutate_either_source_snapshot(self):
        specs = self.broker_specs()
        fx = self.fx_snapshot()
        original_specs = dict(specs)
        original_fx = dict(fx)
        self.calculate(specs=specs, fx=fx)
        self.assertEqual(specs, original_specs)
        self.assertEqual(fx, original_fx)


if __name__ == "__main__":
    unittest.main()
