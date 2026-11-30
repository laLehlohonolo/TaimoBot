import hashlib
import sqlite3
import unittest
from datetime import date, datetime, timezone

from app.institutional_positioning.contracts import ReportFamily
from app.institutional_positioning.raw_artifact_store import (
    RawArtifactStoreDisposition,
    get_raw_artifact,
    init_raw_artifact_store,
    list_raw_artifact_revisions,
    store_raw_artifact,
)
from app.institutional_positioning.raw_intake import RawArtifactSubmission, RawIntakeReason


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


class RawArtifactStoreTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        init_raw_artifact_store(self.connection)

    def tearDown(self):
        self.connection.close()

    def count(self, table):
        return self.connection.execute(
            f"SELECT COUNT(*) AS n FROM {table}"
        ).fetchone()["n"]

    def test_first_valid_artifact_is_stored_as_revision_one(self):
        result = store_raw_artifact(self.connection, submission())
        self.assertEqual(result.disposition, RawArtifactStoreDisposition.STORED_NEW)
        self.assertEqual(result.revision_number, 1)
        self.assertTrue(result.intake_decision.accepted)
        self.assertEqual(self.count("raw_cot_artifact_versions"), 1)
        self.assertEqual(self.count("raw_cot_intake_events"), 1)

    def test_identical_retry_returns_same_artifact_and_adds_no_event(self):
        first = store_raw_artifact(self.connection, submission())
        second = store_raw_artifact(self.connection, submission())
        self.assertEqual(first.artifact_id, second.artifact_id)
        self.assertEqual(second.disposition, RawArtifactStoreDisposition.DUPLICATE)
        self.assertEqual(self.count("raw_cot_artifact_versions"), 1)
        self.assertEqual(self.count("raw_cot_intake_events"), 1)

    def test_same_bytes_with_new_retrieval_envelope_is_duplicate_version_and_audited(self):
        first = store_raw_artifact(self.connection, submission())
        later = submission(
            retrieved_at=datetime(2026, 11, 27, 15, 40, tzinfo=timezone.utc)
        )
        second = store_raw_artifact(self.connection, later)
        self.assertEqual(first.artifact_id, second.artifact_id)
        self.assertEqual(second.disposition, RawArtifactStoreDisposition.DUPLICATE)
        self.assertEqual(self.count("raw_cot_artifact_versions"), 1)
        self.assertEqual(self.count("raw_cot_intake_events"), 2)

    def test_changed_payload_is_preserved_as_new_source_revision(self):
        first = store_raw_artifact(self.connection, submission())
        revised_payload = PAYLOAD + b"revision,2\n"
        revised = submission(
            payload=revised_payload,
            declared_sha256=hashlib.sha256(revised_payload).hexdigest(),
            source_updated_at=datetime(2026, 11, 28, 9, 0, tzinfo=timezone.utc),
            retrieved_at=datetime(2026, 11, 28, 9, 5, tzinfo=timezone.utc),
        )
        second = store_raw_artifact(self.connection, revised)
        self.assertNotEqual(first.artifact_id, second.artifact_id)
        self.assertEqual(second.disposition, RawArtifactStoreDisposition.NEW_SOURCE_REVISION)
        self.assertEqual(second.revision_number, 2)
        revisions = list_raw_artifact_revisions(
            self.connection, "CFTC", "COT_FUTURES_ONLY",
            ReportFamily.LEGACY, date(2026, 11, 24)
        )
        self.assertEqual([row["revision_number"] for row in revisions], [1, 2])

    def test_revised_source_bytes_are_not_overwritten(self):
        first = store_raw_artifact(self.connection, submission())
        revised_payload = PAYLOAD + b"new source version"
        second = store_raw_artifact(self.connection, submission(
            payload=revised_payload,
            declared_sha256=hashlib.sha256(revised_payload).hexdigest(),
        ))
        self.assertEqual(get_raw_artifact(self.connection, first.artifact_id)["payload"], PAYLOAD)
        self.assertEqual(get_raw_artifact(self.connection, second.artifact_id)["payload"], revised_payload)

    def test_hash_mismatch_is_stored_with_quarantine_reason(self):
        result = store_raw_artifact(self.connection, submission(declared_sha256="0" * 64))
        artifact = get_raw_artifact(self.connection, result.artifact_id)
        self.assertEqual(artifact["intake_status"], "QUARANTINED")
        self.assertIn(
            RawIntakeReason.HASH_MISMATCH.value,
            artifact["quarantine_reasons_json"],
        )

    def test_original_bytes_are_stored_exactly(self):
        result = store_raw_artifact(self.connection, submission())
        artifact = get_raw_artifact(self.connection, result.artifact_id)
        self.assertEqual(artifact["payload"], PAYLOAD)
        self.assertEqual(artifact["computed_sha256"], hashlib.sha256(PAYLOAD).hexdigest())

    def test_different_dataset_is_a_distinct_artifact_identity(self):
        first = store_raw_artifact(self.connection, submission())
        second = store_raw_artifact(self.connection, submission(dataset_id="COT_COMBINED"))
        self.assertNotEqual(first.artifact_id, second.artifact_id)
        self.assertEqual(self.count("raw_cot_artifact_versions"), 2)

    def test_artifact_versions_reject_updates(self):
        result = store_raw_artifact(self.connection, submission())
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE raw_cot_artifact_versions SET license_notes = 'changed' WHERE artifact_id = ?",
                (result.artifact_id,),
            )

    def test_artifact_versions_reject_deletes(self):
        result = store_raw_artifact(self.connection, submission())
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "DELETE FROM raw_cot_artifact_versions WHERE artifact_id = ?",
                (result.artifact_id,),
            )

    def test_intake_events_reject_updates_and_deletes(self):
        store_raw_artifact(self.connection, submission())
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE raw_cot_intake_events SET disposition = 'DUPLICATE'"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute("DELETE FROM raw_cot_intake_events")

    def test_non_bytes_payload_is_not_persisted(self):
        with self.assertRaises(ValueError):
            store_raw_artifact(self.connection, submission(payload="not bytes"))
        self.assertEqual(self.count("raw_cot_artifact_versions"), 0)
        self.assertEqual(self.count("raw_cot_intake_events"), 0)

    def test_new_revision_does_not_become_analysis_or_execution_eligible(self):
        result = store_raw_artifact(self.connection, submission())
        self.assertFalse(result.intake_decision.analysis_eligible)
        self.assertFalse(result.intake_decision.backtest_eligible)
        self.assertFalse(result.intake_decision.execution_eligible)


if __name__ == "__main__":
    unittest.main()
