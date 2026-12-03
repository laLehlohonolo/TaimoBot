import unittest
from datetime import datetime, timezone

from app.instruments import calculate_fx_verified_stop_risk


class FxRiskAccountCurrencyCompositionTests(unittest.TestCase):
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

    def calculate(self, specs=None, fx=None, account_currency="ZAR"):
        return calculate_fx_verified_stop_risk(
            1.10000, 1.09990, 0.03,
            self.specifications() if specs is None else specs,
            "ExampleBroker", "XAUUSD", account_currency, "USD",
            self.fx_snapshot() if fx is None else fx,
            "ExampleFX", now=self.now,
        )

    def test_broker_account_currency_mismatch_blocks_before_fx_calculation(self):
        specs = self.specifications()
        specs["account_currency"] = "EUR"
        with self.assertRaisesRegex(ValueError, "account currency"):
            self.calculate(specs=specs)

    def test_fx_conversion_target_must_match_the_requested_account_currency(self):
        with self.assertRaisesRegex(ValueError, "quote currency"):
            self.calculate(fx=self.fx_snapshot(
                pair="USD/EUR", quote_currency="EUR"
            ))

    def test_successful_result_reports_one_consistent_account_currency(self):
        result = self.calculate()
        self.assertEqual(result["account_currency"], "ZAR")
        self.assertEqual(result["broker_provenance"]["account_currency"], "ZAR")
        self.assertEqual(result["fx_conversion"]["to_currency"], "ZAR")

    def test_currency_code_case_and_surrounding_whitespace_normalize_consistently(self):
        specs = self.specifications()
        specs["account_currency"] = " zar "
        specs["quote_currency"] = " usd "
        fx = self.fx_snapshot(
            pair=" usd / zar ",
            base_currency=" usd ",
            quote_currency=" zar ",
        )
        result = self.calculate(specs=specs, fx=fx)
        self.assertEqual(result["account_currency"], "ZAR")
        self.assertEqual(result["broker_provenance"]["quote_currency"], "USD")
        self.assertEqual(result["fx_conversion"]["pair"], "USD/ZAR")
        self.assertEqual(result["fx_conversion"]["to_currency"], "ZAR")


if __name__ == "__main__":
    unittest.main()
