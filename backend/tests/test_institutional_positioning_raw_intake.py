import hashlib
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from app.institutional_positioning.contracts import ReportFamily
from app.institutional_positioning.raw_intake import (
    RawArtifactSubmission,
    RawIntakeReason,
    RawIntakeStatus,
    assess_raw_artifact,
)


PAYLOAD = b"report_date,contract_market_code\n2026-11-24,088691\n"


def submission(**overrides):
    values = {
        "source_id": "CFTC",
        "dataset_id": "COT_FUTURES_ONLY",
        "report_family": ReportFamily.LEGACY,
        "report_date": date(2026, 11, 24),
        "published_at": datetime(2026, 11, 27, 15, 30, tzinfo=timezone.utc),
        "retrieved_at": datetime(2026, 11, 27, 15, 35, tzinfo=timezone.utc),
        "source_updated_at": None,
        "schema_version": "cftc-csv-v1",
        "source_uri": "https://www.cftc.gov/example/report.csv",
        "license_notes": "Public source; retain attribution and source URL.",
        "payload": PAYLOAD,
        "declared_sha256": hashlib.sha256(PAYLOAD).hexdigest(),
    }
    values.update(overrides)
    return RawArtifactSubmission(**values)


class RawCOTIntakeContractTests(unittest.TestCase):
    def test_valid_source_artifact_is_accepted_only_for_quarantine_storage(self):
        result = assess_raw_artifact(submission())
        self.assertTrue(result.accepted)
        self.assertEqual(
            result.status,
            RawIntakeStatus.ACCEPTED_FOR_QUARANTINED_STORAGE,
        )
        self.assertEqual(result.reasons, ())

    def test_computed_sha256_is_preserved(self):
        result = assess_raw_artifact(submission())
        self.assertEqual(result.computed_sha256, hashlib.sha256(PAYLOAD).hexdigest())

    def test_byte_count_matches_original_payload(self):
        result = assess_raw_artifact(submission())
        self.assertEqual(result.byte_count, len(PAYLOAD))

    def test_payload_hash_mismatch_is_quarantined(self):
        result = assess_raw_artifact(submission(declared_sha256="0" * 64))
        self.assertFalse(result.accepted)
        self.assertIn(RawIntakeReason.HASH_MISMATCH, result.reasons)

    def test_malformed_hash_is_quarantined(self):
        result = assess_raw_artifact(submission(declared_sha256="not-a-hash"))
        self.assertIn(RawIntakeReason.HASH_MISSING_OR_MALFORMED, result.reasons)

    def test_uppercase_sha256_is_accepted(self):
        digest = hashlib.sha256(PAYLOAD).hexdigest().upper()
        self.assertTrue(assess_raw_artifact(submission(declared_sha256=digest)).accepted)

    def test_empty_payload_is_quarantined(self):
        result = assess_raw_artifact(submission(payload=b"", declared_sha256=hashlib.sha256(b"").hexdigest()))
        self.assertIn(RawIntakeReason.EMPTY_PAYLOAD, result.reasons)

    def test_non_bytes_payload_is_quarantined(self):
        result = assess_raw_artifact(submission(payload="raw text"))
        self.assertIn(RawIntakeReason.PAYLOAD_NOT_BYTES, result.reasons)

    def test_source_id_must_be_nonempty(self):
        result = assess_raw_artifact(submission(source_id=" "))
        self.assertIn(RawIntakeReason.INVALID_SOURCE_ID, result.reasons)

    def test_dataset_id_must_be_nonempty(self):
        result = assess_raw_artifact(submission(dataset_id=""))
        self.assertIn(RawIntakeReason.INVALID_DATASET_ID, result.reasons)

    def test_report_family_must_be_typed(self):
        result = assess_raw_artifact(submission(report_family="LEGACY"))
        self.assertIn(RawIntakeReason.INVALID_REPORT_FAMILY, result.reasons)

    def test_report_date_must_be_calendar_date(self):
        result = assess_raw_artifact(submission(report_date=datetime(2026, 11, 24, tzinfo=timezone.utc)))
        self.assertIn(RawIntakeReason.INVALID_REPORT_DATE, result.reasons)

    def test_publication_timestamp_must_be_timezone_aware(self):
        result = assess_raw_artifact(submission(published_at=datetime(2026, 11, 27, 15, 30)))
        self.assertIn(RawIntakeReason.INVALID_PUBLISHED_AT, result.reasons)

    def test_retrieval_timestamp_must_be_timezone_aware(self):
        result = assess_raw_artifact(submission(retrieved_at=datetime(2026, 11, 27, 15, 35)))
        self.assertIn(RawIntakeReason.INVALID_RETRIEVED_AT, result.reasons)

    def test_retrieval_cannot_precede_publication(self):
        result = assess_raw_artifact(submission(
            retrieved_at=datetime(2026, 11, 27, 15, 29, tzinfo=timezone.utc)
        ))
        self.assertIn(RawIntakeReason.RETRIEVED_BEFORE_PUBLICATION, result.reasons)

    def test_source_update_must_be_timezone_aware(self):
        result = assess_raw_artifact(submission(source_updated_at=datetime(2026, 11, 27, 15, 40)))
        self.assertIn(RawIntakeReason.INVALID_SOURCE_UPDATED_AT, result.reasons)

    def test_source_update_cannot_precede_publication(self):
        result = assess_raw_artifact(submission(
            source_updated_at=datetime(2026, 11, 27, 15, 29, tzinfo=timezone.utc)
        ))
        self.assertIn(RawIntakeReason.SOURCE_UPDATE_BEFORE_PUBLICATION, result.reasons)

    def test_schema_version_must_be_nonempty(self):
        result = assess_raw_artifact(submission(schema_version=""))
        self.assertIn(RawIntakeReason.INVALID_SCHEMA_VERSION, result.reasons)

    def test_source_uri_must_use_https(self):
        result = assess_raw_artifact(submission(source_uri="http://example.com/report.csv"))
        self.assertIn(RawIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_license_notes_must_be_nonempty(self):
        result = assess_raw_artifact(submission(license_notes=" "))
        self.assertIn(RawIntakeReason.INVALID_LICENSE_NOTES, result.reasons)

    def test_source_update_after_publication_is_valid(self):
        result = assess_raw_artifact(submission(
            source_updated_at=datetime(2026, 11, 27, 15, 40, tzinfo=timezone.utc)
        ))
        self.assertTrue(result.accepted)

    def test_accepted_artifact_never_becomes_analysis_eligible(self):
        result = assess_raw_artifact(submission())
        self.assertFalse(result.analysis_eligible)
        self.assertFalse(result.backtest_eligible)
        self.assertFalse(result.execution_eligible)

    def test_invalid_artifact_is_never_analysis_eligible(self):
        result = assess_raw_artifact(submission(source_uri="file:///tmp/report.csv"))
        self.assertFalse(result.analysis_eligible)
        self.assertFalse(result.backtest_eligible)
        self.assertFalse(result.execution_eligible)

    def test_intake_does_not_mutate_source_bytes(self):
        original = submission()
        before = original.payload
        assess_raw_artifact(original)
        self.assertEqual(original.payload, before)


if __name__ == "__main__":
    unittest.main()
