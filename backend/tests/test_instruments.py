import unittest
from datetime import datetime, timedelta, timezone

from app.instruments import (
    INSTRUMENTS,
    calculate_fx_verified_stop_risk,
    calculate_monetary_stop_risk,
    get_instrument,
    list_instruments,
    normalize_trade_volume,
    require_execution_approval,
    validate_broker_specification_provenance,
    validate_broker_specifications,
    validate_fx_conversion_snapshot,
)


class InstrumentReadinessTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
        self.specs = {
            "tick_size": 0.1,
            "tick_value": 1.0,
            "contract_size": 100.0,
            "minimum_volume": 0.1,
            "maximum_volume": 10.0,
            "volume_step": 0.1,
            "quote_to_account_rate": 18.0,
            "tick_value_basis": "QUOTE_CURRENCY_PER_TICK_PER_LOT",
            "broker": "ExampleBroker",
            "symbol": "XAUUSD",
            "specification_source": "broker contract specification",
            "source_reference": "https://broker.example.test/specs/xauusd",
            "observed_at": "2026-12-28T11:59:00+00:00",
            "quote_currency": "USD",
            "account_currency": "ZAR",
        }

    def test_catalogue_returns_detached_records(self):
        instruments = list_instruments()
        self.assertIn("XAUUSD", [item["symbol"] for item in instruments])
        instruments[0]["symbol"] = "MUTATED"
        self.assertEqual(get_instrument("xauusd")["symbol"], "XAUUSD")
        with self.assertRaises(TypeError):
            INSTRUMENTS["XAUUSD"]["symbol"] = "MUTATED"

    def test_unknown_catalogue_symbol_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "not in the approved observation catalogue"):
            get_instrument("UNKNOWN")

    def test_broker_specifications_accept_valid_positive_values(self):
        result = validate_broker_specifications(self.specs)
        self.assertEqual(result["minimum_volume"], 0.1)
        self.assertEqual(result["maximum_volume"], 10.0)

    def test_broker_specifications_reject_missing_and_nonpositive_values(self):
        incomplete = dict(self.specs)
        incomplete.pop("tick_value")
        with self.assertRaisesRegex(ValueError, "Missing broker specification fields"):
            validate_broker_specifications(incomplete)
        invalid = dict(self.specs, tick_value=0)
        with self.assertRaisesRegex(ValueError, "finite positive number"):
            validate_broker_specifications(invalid)

    def test_broker_specifications_reject_boolean_and_invalid_volume_bounds(self):
        with self.assertRaisesRegex(ValueError, "finite positive number"):
            validate_broker_specifications(dict(self.specs, tick_size=True))
        with self.assertRaisesRegex(ValueError, "Minimum volume cannot exceed"):
            validate_broker_specifications(dict(self.specs, minimum_volume=11))

    def test_provenance_requires_matching_scope_and_fresh_timestamp(self):
        result = validate_broker_specification_provenance(
            self.specs, "ExampleBroker", "XAUUSD", "ZAR",
            now=self.now, max_age_seconds=300,
        )
        self.assertTrue(result["validated"])
        self.assertEqual(result["mode"], "provenance_gate_only")
        with self.assertRaisesRegex(ValueError, "does not match the requested broker"):
            validate_broker_specification_provenance(
                self.specs, "OtherBroker", "XAUUSD", "ZAR",
                now=self.now,
            )

    def test_provenance_rejects_stale_future_and_naive_timestamps(self):
        stale = dict(self.specs, observed_at="2026-12-28T11:00:00+00:00")
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_broker_specification_provenance(
                stale, "ExampleBroker", "XAUUSD", "ZAR",
                now=self.now, max_age_seconds=300,
            )
        future = dict(self.specs, observed_at="2026-12-28T12:01:00+00:00")
        with self.assertRaisesRegex(ValueError, "future"):
            validate_broker_specification_provenance(
                future, "ExampleBroker", "XAUUSD", "ZAR", now=self.now,
            )
        naive = dict(self.specs, observed_at="2026-12-28T11:59:00")
        with self.assertRaisesRegex(ValueError, "timezone offset"):
            validate_broker_specification_provenance(
                naive, "ExampleBroker", "XAUUSD", "ZAR", now=self.now,
            )

    def test_volume_is_rounded_down_to_step(self):
        self.assertEqual(normalize_trade_volume(0.29, self.specs), 0.2)

    def test_volume_rejects_below_minimum_above_maximum_and_invalid_values(self):
        for value in (0.05, 10.1, 0, float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    normalize_trade_volume(value, self.specs)

    def test_monetary_risk_uses_tick_value_volume_and_conversion(self):
        result = calculate_monetary_stop_risk(2000.0, 1999.0, 0.2, self.specs)
        self.assertEqual(result["tick_count"], 10)
        self.assertEqual(result["normalized_volume"], 0.2)
        self.assertAlmostEqual(result["monetary_risk"], 36.0)
        self.assertEqual(result["mode"], "calculation_only")

    def test_monetary_risk_rejects_missing_basis_and_off_tick_stop(self):
        no_basis = dict(self.specs)
        no_basis.pop("tick_value_basis")
        with self.assertRaisesRegex(ValueError, "tick_value_basis"):
            calculate_monetary_stop_risk(2000, 1999, 0.2, no_basis)
        with self.assertRaisesRegex(ValueError, "exact multiple"):
            calculate_monetary_stop_risk(2000, 1999.95, 0.2, self.specs)

    def test_fx_quote_validates_direction_freshness_and_uses_ask(self):
        snapshot = {
            "provider": "ExampleFX",
            "pair": "USD/ZAR",
            "base_currency": "USD",
            "quote_currency": "ZAR",
            "bid": 18.0,
            "ask": 18.1,
            "observed_at": "2026-12-28T11:59:00+00:00",
            "source_reference": "https://fx.example.test/USDZAR",
        }
        result = validate_fx_conversion_snapshot(
            snapshot, "ExampleFX", "USD", "ZAR", now=self.now,
        )
        self.assertEqual(result["conversion_rate"], 18.1)
        self.assertEqual(result["conversion_side"], "ASK")
        with self.assertRaisesRegex(ValueError, "direction"):
            validate_fx_conversion_snapshot(
                snapshot, "ExampleFX", "ZAR", "USD", now=self.now,
            )

    def test_fx_quote_rejects_invalid_spread_and_stale_quote(self):
        snapshot = {
            "provider": "ExampleFX", "pair": "USD/ZAR",
            "base_currency": "USD", "quote_currency": "ZAR",
            "bid": 18.1, "ask": 18.0,
            "observed_at": "2026-12-28T11:59:00+00:00",
            "source_reference": "https://fx.example.test/USDZAR",
        }
        with self.assertRaisesRegex(ValueError, "ask cannot be below"):
            validate_fx_conversion_snapshot(
                snapshot, "ExampleFX", "USD", "ZAR", now=self.now,
            )
        stale = dict(snapshot, bid=18.0, ask=18.1, observed_at="2026-12-28T11:00:00+00:00")
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_fx_conversion_snapshot(
                stale, "ExampleFX", "USD", "ZAR",
                now=self.now, max_age_seconds=300,
            )

    def test_fx_verified_risk_is_calculation_only_and_uses_fx_ask(self):
        fx_snapshot = {
            "provider": "ExampleFX",
            "pair": "USD/ZAR",
            "base_currency": "USD",
            "quote_currency": "ZAR",
            "bid": 18.0,
            "ask": 18.1,
            "observed_at": "2026-12-28T11:59:00+00:00",
            "source_reference": "https://fx.example.test/USDZAR",
        }
        result = calculate_fx_verified_stop_risk(
            2000.0, 1999.0, 0.2, self.specs,
            "ExampleBroker", "XAUUSD", "ZAR", "USD",
            fx_snapshot, "ExampleFX", now=self.now,
        )
        self.assertAlmostEqual(result["monetary_risk"], 36.2)
        self.assertEqual(
            result["mode"], "independently_fx_validated_calculation_only"
        )
        self.assertEqual(result["fx_conversion"]["conversion_side"], "ASK")

    def test_execution_approval_remains_xauusd_only(self):
        self.assertEqual(require_execution_approval("xauusd"), "XAUUSD")
        for symbol in ("EURUSD", "GBPUSD", "R_10", "1HZ10V", "UNKNOWN"):
            with self.subTest(symbol=symbol):
                with self.assertRaisesRegex(ValueError, "observation-only"):
                    require_execution_approval(symbol)


if __name__ == "__main__":
    unittest.main()
