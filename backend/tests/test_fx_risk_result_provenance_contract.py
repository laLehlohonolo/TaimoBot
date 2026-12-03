import unittest
from datetime import datetime, timezone

from app.instruments import calculate_fx_verified_stop_risk


class FxRiskResultProvenanceContractTests(unittest.TestCase):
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

    def fx_snapshot(self):
        return {
            "provider": "ExampleFX",
            "pair": "USD/ZAR",
            "base_currency": "USD",
            "quote_currency": "ZAR",
            "bid": 18.49,
            "ask": 18.51,
            "observed_at": "2026-12-03T10:00:00Z",
            "source_reference": "fx-snapshot-001",
        }

    def calculate(self, specs=None, fx=None):
        return calculate_fx_verified_stop_risk(
            1.10000, 1.09990, 0.03,
            self.specifications() if specs is None else specs,
            "ExampleBroker", "XAUUSD", "ZAR", "USD",
            self.fx_snapshot() if fx is None else fx,
            "ExampleFX", now=self.now,
        )

    def test_result_retains_broker_contract_provenance_fields(self):
        result = self.calculate()
        provenance = result["broker_provenance"]
        self.assertEqual(provenance["broker"], "ExampleBroker")
        self.assertEqual(provenance["symbol"], "XAUUSD")
        self.assertEqual(provenance["specification_source"], "official_contract_metadata")
        self.assertEqual(provenance["source_reference"], "contract-snapshot-001")
        self.assertEqual(provenance["quote_currency"], "USD")
        self.assertEqual(provenance["account_currency"], "ZAR")
        self.assertTrue(provenance["validated"])
        self.assertEqual(provenance["mode"], "provenance_gate_only")

    def test_result_retains_fx_quote_identity_and_conservative_conversion_details(self):
        result = self.calculate()
        conversion = result["fx_conversion"]
        self.assertEqual(conversion["provider"], "ExampleFX")
        self.assertEqual(conversion["pair"], "USD/ZAR")
        self.assertEqual(conversion["from_currency"], "USD")
        self.assertEqual(conversion["to_currency"], "ZAR")
        self.assertEqual(conversion["source_reference"], "fx-snapshot-001")
        self.assertEqual(conversion["conversion_side"], "ASK")
        self.assertAlmostEqual(conversion["conversion_rate"], 18.51)
        self.assertEqual(conversion["mode"], "fx_conversion_validation_only")

    def test_broker_and_fx_provenance_report_their_own_quote_ages(self):
        result = self.calculate()
        self.assertEqual(result["broker_provenance"]["age_seconds"], 120.0)
        self.assertEqual(result["fx_conversion"]["age_seconds"], 120.0)
        self.assertEqual(result["broker_provenance"]["max_age_seconds"], 300.0)
        self.assertEqual(result["fx_conversion"]["max_age_seconds"], 300.0)

    def test_fx_result_is_calculation_only_and_does_not_claim_authentication_or_approval(self):
        result = self.calculate()
        self.assertEqual(result["mode"], "independently_fx_validated_calculation_only")
        self.assertNotIn("authenticated", result)
        self.assertNotIn("approved", result)
        self.assertNotIn("execution", result)

    def test_fx_input_snapshot_is_not_mutated(self):
        fx = self.fx_snapshot()
        original = dict(fx)
        self.calculate(fx=fx)
        self.assertEqual(fx, original)


if __name__ == "__main__":
    unittest.main()
