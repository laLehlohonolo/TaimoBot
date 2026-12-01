import unittest
from datetime import date, datetime, timezone

from app.institutional_positioning.bpr_contracts import (
    BPRBankType, BPRReportType, BPRSourceObservation, BPRValidationError,
)


FUTURES = (
    ("long_futures", "1200"), ("long_futures_percent", "12.5"),
    ("short_futures", "800"), ("short_futures_percent", "8.3"),
    ("open_interest", "9600"),
)
OPTIONS = (
    ("long_calls", "120"), ("long_calls_percent", "2.5"),
    ("short_calls", "80"), ("short_calls_percent", "1.7"),
    ("call_open_interest", "4800"), ("long_puts", "90"),
    ("long_puts_percent", "1.9"), ("short_puts", "110"),
    ("short_puts_percent", "2.3"), ("put_open_interest", "4700"),
)


def make_observation(**overrides):
    values = {
        "report_type": BPRReportType.FUTURES,
        "bank_type": BPRBankType.US_BANKS,
        "report_date": date(2026, 11, 3),
        "commodity": "GOLD",
        "metrics": FUTURES,
        "bank_count": 5,
        "market_total_bank_count": 9,
        "source_document_uri": "https://www.cftc.gov/MarketReports/BankParticipationReports/index.htm",
        "source_document_sha256": "a" * 64,
        "published_at": datetime(2026, 11, 3, 15, 0, tzinfo=timezone.utc),
        "retrieved_at": datetime(2026, 11, 3, 15, 5, tzinfo=timezone.utc),
    }
    values.update(overrides)
    return BPRSourceObservation(**values)


class BPRSourceObservationTests(unittest.TestCase):
    def test_valid_futures_row_is_accepted(self):
        row = make_observation()
        self.assertEqual(row.metrics_by_name["long_futures"], "1200")

    def test_valid_gross_options_row_uses_separate_call_and_put_fields(self):
        row = make_observation(report_type=BPRReportType.GROSS_OPTIONS, metrics=OPTIONS)
        self.assertIn("call_open_interest", row.metrics_by_name)
        self.assertIn("put_open_interest", row.metrics_by_name)

    def test_non_us_bank_category_is_distinct(self):
        row = make_observation(bank_type=BPRBankType.NON_US_BANKS)
        self.assertEqual(row.bank_type, BPRBankType.NON_US_BANKS)

    def test_suppressed_bank_count_is_none_not_zero(self):
        row = make_observation(bank_count=None, market_total_bank_count=7)
        self.assertIsNone(row.bank_count)
        self.assertEqual(row.market_total_bank_count, 7)

    def test_suppressed_count_without_disclosed_market_total_is_rejected(self):
        with self.assertRaises(BPRValidationError):
            make_observation(bank_count=None, market_total_bank_count=None)

    def test_wrong_metric_set_for_report_type_is_rejected(self):
        with self.assertRaises(BPRValidationError):
            make_observation(report_type=BPRReportType.GROSS_OPTIONS)

    def test_duplicate_metric_names_are_rejected(self):
        with self.assertRaises(BPRValidationError):
            make_observation(metrics=FUTURES + (("long_futures", "1"),))

    def test_negative_count_is_rejected(self):
        metrics = tuple((k, "-1" if k == "long_futures" else v) for k, v in FUTURES)
        with self.assertRaises(BPRValidationError):
            make_observation(metrics=metrics)

    def test_fractional_contract_count_is_rejected(self):
        metrics = tuple((k, "1.5" if k == "long_futures" else v) for k, v in FUTURES)
        with self.assertRaises(BPRValidationError):
            make_observation(metrics=metrics)

    def test_non_finite_metric_is_rejected(self):
        metrics = tuple((k, "NaN" if k == "long_futures" else v) for k, v in FUTURES)
        with self.assertRaises(BPRValidationError):
            make_observation(metrics=metrics)

    def test_percentage_above_100_is_rejected(self):
        metrics = tuple((k, "100.1" if k == "long_futures_percent" else v) for k, v in FUTURES)
        with self.assertRaises(BPRValidationError):
            make_observation(metrics=metrics)

    def test_options_counts_are_validated_independently(self):
        metrics = tuple((k, "-2" if k == "long_puts" else v) for k, v in OPTIONS)
        with self.assertRaises(BPRValidationError):
            make_observation(report_type=BPRReportType.GROSS_OPTIONS, metrics=metrics)

    def test_source_hash_must_be_hex(self):
        with self.assertRaises(BPRValidationError):
            make_observation(source_document_sha256="z" * 64)

    def test_report_date_must_be_a_calendar_date(self):
        from datetime import datetime, timezone
        with self.assertRaises(BPRValidationError):
            make_observation(report_date=datetime(2026, 11, 3, tzinfo=timezone.utc))

    def test_naive_publication_timestamp_is_rejected(self):
        with self.assertRaises(BPRValidationError):
            make_observation(published_at=datetime(2026, 11, 3, 15, 0))

    def test_naive_retrieval_timestamp_is_rejected(self):
        with self.assertRaises(BPRValidationError):
            make_observation(retrieved_at=datetime(2026, 11, 3, 15, 5))

    def test_retrieval_before_publication_is_rejected(self):
        with self.assertRaises(BPRValidationError):
            make_observation(
                published_at=datetime(2026, 11, 3, 15, 5, tzinfo=timezone.utc),
                retrieved_at=datetime(2026, 11, 3, 15, 0, tzinfo=timezone.utc),
            )

    def test_relative_source_uri_is_rejected(self):
        with self.assertRaises(BPRValidationError):
            make_observation(source_document_uri="https:///missing-host")

    def test_metrics_are_stored_as_immutable_tuple(self):
        row = make_observation()
        self.assertIsInstance(row.metrics, tuple)


if __name__ == "__main__":
    unittest.main()
