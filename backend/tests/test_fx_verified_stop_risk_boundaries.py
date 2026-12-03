import unittest
from datetime import datetime, timezone

from app.instruments import calculate_fx_verified_stop_risk


class FxVerifiedStopRiskBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 10, 2, tzinfo=timezone.utc)

    def broker_specs(self):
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
            "observed_at": "2026-12-03T10:00:00Z",
        }

    def fx_snapshot(self, **overrides):
        snapshot = {
            "provider": "ExampleFX",
            "pair": "USD/ZAR",
            "base_currency": "USD",
            "quote_currency": "ZAR",
            "bid": 18.49,
            "ask": 18.51,
            "observed_at": "2026-12-03T10:00:00Z",
            "source_reference": "fx-snapshot-001",
        }
        snapshot.update(overrides)
        return snapshot

    def calculate(self, specs=None, fx=None, **kwargs):
        return calculate_fx_verified_stop_risk(
            1.10000, 1.09990, 0.03,
            self.broker_specs() if specs is None else specs,
            "ExampleBroker", "XAUUSD", "ZAR", "USD",
            self.fx_snapshot() if fx is None else fx,
            "ExampleFX", now=self.now, **kwargs,
        )

    def test_future_dated_independent_fx_quote_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "future"):
            self.calculate(fx=self.fx_snapshot(observed_at="2026-12-03T10:02:01Z"))

    def test_stale_broker_contract_snapshot_blocks_risk_calculation(self):
        specs = self.broker_specs()
        specs["observed_at"] = "2026-12-03T09:56:59Z"
        with self.assertRaisesRegex(ValueError, "stale"):
            self.calculate(specs=specs)

    def test_fx_quote_must_convert_into_the_requested_account_currency(self):
        with self.assertRaisesRegex(ValueError, "quote currency"):
            self.calculate(fx=self.fx_snapshot(
                pair="USD/EUR", quote_currency="EUR"
            ))

    def test_requested_quote_currency_must_match_broker_contract_metadata(self):
        with self.assertRaisesRegex(ValueError, "quote currency"):
            calculate_fx_verified_stop_risk(
                1.10000, 1.09990, 0.03,
                self.broker_specs(),
                "ExampleBroker", "XAUUSD", "ZAR", "EUR",
                self.fx_snapshot(), "ExampleFX", now=self.now,
            )

    def test_independent_fx_ask_is_used_without_mutating_broker_snapshot(self):
        specs = self.broker_specs()
        original = dict(specs)
        result = self.calculate(specs=specs)
        self.assertEqual(specs, original)
        self.assertAlmostEqual(result["quote_to_account_rate"], 18.51)
        self.assertAlmostEqual(result["monetary_risk"], 5.553)
        self.assertEqual(result["mode"], "independently_fx_validated_calculation_only")
        self.assertNotIn("approved", result)

    def test_invalid_volume_is_rejected_before_a_risk_result_is_returned(self):
        with self.assertRaisesRegex(ValueError, "below the broker minimum"):
            calculate_fx_verified_stop_risk(
                1.10000, 1.09990, 0.009,
                self.broker_specs(),
                "ExampleBroker", "XAUUSD", "ZAR", "USD",
                self.fx_snapshot(), "ExampleFX", now=self.now,
            )


if __name__ == "__main__":
    unittest.main()
