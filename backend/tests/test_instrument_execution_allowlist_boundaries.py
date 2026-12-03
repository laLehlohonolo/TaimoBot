import unittest

from app.instruments import (
    EXECUTION_ENABLED_SYMBOLS,
    INSTRUMENTS,
    get_instrument,
    list_instruments,
    require_execution_approval,
)


class InstrumentExecutionAllowlistBoundaryTests(unittest.TestCase):
    def test_execution_allowlist_contains_only_the_existing_gold_baseline(self):
        self.assertEqual(EXECUTION_ENABLED_SYMBOLS, frozenset({"XAUUSD"}))

    def test_every_observation_candidate_remains_blocked_from_execution(self):
        candidates = [
            symbol for symbol, record in INSTRUMENTS.items()
            if record["role"] == "initial_observation_candidate"
        ]
        self.assertTrue(candidates)
        for symbol in candidates:
            with self.subTest(symbol=symbol):
                with self.assertRaisesRegex(ValueError, "observation-only"):
                    require_execution_approval(symbol)

    def test_registry_and_nested_instrument_records_are_immutable(self):
        with self.assertRaises(TypeError):
            INSTRUMENTS["USDJPY"] = {"symbol": "USDJPY"}
        with self.assertRaises(TypeError):
            INSTRUMENTS["EURUSD"]["role"] = "execution_enabled"

    def test_detached_catalogue_list_cannot_change_execution_eligibility(self):
        records = list_instruments()
        for record in records:
            record["role"] = "execution_enabled"
        self.assertEqual(
            get_instrument("EURUSD")["role"],
            "initial_observation_candidate",
        )
        with self.assertRaisesRegex(ValueError, "observation-only"):
            require_execution_approval("EURUSD")

    def test_execution_approval_normalizes_whitespace_and_case(self):
        self.assertEqual(require_execution_approval("  xauusd  "), "XAUUSD")
        with self.assertRaisesRegex(ValueError, "observation-only"):
            require_execution_approval("  eurusd  ")


if __name__ == "__main__":
    unittest.main()
