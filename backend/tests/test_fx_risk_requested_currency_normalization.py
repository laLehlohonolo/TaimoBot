import unittest
from datetime import datetime, timezone

from app.instruments import calculate_fx_verified_stop_risk


class FxRiskRequestedCurrencyNormalizationTests(unittest.TestCase):
    def test_requested_currency_case_and_whitespace_normalize_consistently(self):
        now = datetime(2026, 12, 3, 10, 2, tzinfo=timezone.utc)
        specifications = {
            "tick_size": 0.00001,
            "tick_value": 1.0,
            "contract_size": 100000,
            "minimum_volume": 0.01,
            "maximum_volume": 100.0,
            "volume_step": 0.01,
            "quote_to_account_rate": 999.0,
            "tick_value_basis": "QUOTE_CURRENCY_PER_TICK_PER_LOT",
            "quote_currency": " usd ",
            "account_currency": " zar ",
            "broker": "ExampleBroker",
            "symbol": "XAUUSD",
            "specification_source": "official_contract_metadata",
            "source_reference": "contract-snapshot-001",
            "observed_at": "2026-12-03T10:00:00Z",
        }
        fx_snapshot = {
            "provider": "ExampleFX",
            "pair": "usd/zar",
            "base_currency": "usd",
            "quote_currency": "zar",
            "bid": 18.49,
            "ask": 18.51,
            "observed_at": "2026-12-03T10:00:00Z",
            "source_reference": "fx-snapshot-001",
        }

        result = calculate_fx_verified_stop_risk(
            1.10000, 1.09990, 0.03,
            specifications,
            "ExampleBroker", "XAUUSD", " zar ", " usd ",
            fx_snapshot, "ExampleFX", now=now,
        )

        self.assertEqual(result["quote_currency"], "USD")
        self.assertEqual(result["account_currency"], "ZAR")
        self.assertEqual(result["broker_provenance"]["quote_currency"], "USD")
        self.assertEqual(result["broker_provenance"]["account_currency"], "ZAR")
        self.assertEqual(result["fx_conversion"]["from_currency"], "USD")
        self.assertEqual(result["fx_conversion"]["to_currency"], "ZAR")
        self.assertEqual(result["fx_conversion"]["pair"], "USD/ZAR")


if __name__ == "__main__":
    unittest.main()
