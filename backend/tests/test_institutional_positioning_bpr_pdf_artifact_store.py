import hashlib
import sqlite3
import unittest
from datetime import date, datetime, timezone

from app.institutional_positioning.bpr_pdf_intake import BPRPDFArtifactSubmission
from app.institutional_positioning.bpr_pdf_artifact_store import (
    BPRPDFStoreDisposition,
    get_bpr_pdf_artifact,
    init_bpr_pdf_artifact_store,
    list_bpr_pdf_revisions,
    store_bpr_pdf_artifact,
)


PDF = b"%PDF-1.7\n% quarantined BPR fixture\n"
PUBLISHED = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
RETRIEVED = datetime(2026, 11, 1, 9, 5, tzinfo=timezone.utc)


def submission(**overrides):
    values = {
        "source_id": "CFTC",
        "dataset_id": "CFTC_BPR_MONTHLY_PDF",
        "report_date": date(2026, 10, 1),
        "published_at": PUBLISHED,
        "retrieved_at": RETRIEVED,
        "source_uri": "https://www.cftc.gov/MarketReports/BankParticipationReports/index.htm",
        "license_notes": "Official CFTC public report; retain source attribution.",
        "filename": "bpr-october-2026.pdf",
        "payload": PDF,
        "declared_sha256": hashlib.sha256(PDF).hexdigest(),
    }
    values.update(overrides)
    return BPRPDFArtifactSubmission(**values)


class BPRPDFArtifactStoreTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        init_bpr_pdf_artifact_store(self.connection)

    def tearDown(self):
        self.connection.close()

    def count(self, table):
        return self.connection.execute(
            f"SELECT COUNT(*) AS n FROM {table}"
        ).fetchone()["n"]

    def test_first_valid_pdf_is_stored_as_revision_one(self):
        result = store_bpr_pdf_artifact(self.connection, submission())
        self.assertEqual(result.disposition, BPRPDFStoreDisposition.STORED_NEW)
        self.assertEqual(result.revision_number, 1)
        self.assertTrue(result.intake_decision.accepted)
        self.assertEqual(self.count("bpr_pdf_artifact_versions"), 1)
        self.assertEqual(self.count("bpr_pdf_intake_events"), 1)

    def test_identical_retry_returns_same_artifact_without_duplicate_event(self):
        first = store_bpr_pdf_artifact(self.connection, submission())
        second = store_bpr_pdf_artifact(self.connection, submission())
        self.assertEqual(first.artifact_id, second.artifact_id)
        self.assertEqual(second.disposition, BPRPDFStoreDisposition.DUPLICATE)
        self.assertEqual(self.count("bpr_pdf_artifact_versions"), 1)
        self.assertEqual(self.count("bpr_pdf_intake_events"), 1)

    def test_same_bytes_with_new_retrieval_envelope_adds_audit_event(self):
        first = store_bpr_pdf_artifact(self.connection, submission())
        later = submission(retrieved_at=datetime(2026, 11, 1, 9, 10, tzinfo=timezone.utc))
        second = store_bpr_pdf_artifact(self.connection, later)
        self.assertEqual(first.artifact_id, second.artifact_id)
        self.assertEqual(second.disposition, BPRPDFStoreDisposition.DUPLICATE)
        self.assertEqual(self.count("bpr_pdf_artifact_versions"), 1)
        self.assertEqual(self.count("bpr_pdf_intake_events"), 2)

    def test_changed_bytes_are_stored_as_new_immutable_revision(self):
        first = store_bpr_pdf_artifact(self.connection, submission())
        changed = PDF + b"% source correction\n"
        second = store_bpr_pdf_artifact(self.connection, submission(
            payload=changed,
            declared_sha256=hashlib.sha256(changed).hexdigest(),
            retrieved_at=datetime(2026, 11, 2, 9, 5, tzinfo=timezone.utc),
        ))
        self.assertNotEqual(first.artifact_id, second.artifact_id)
        self.assertEqual(second.disposition, BPRPDFStoreDisposition.NEW_SOURCE_REVISION)
        self.assertEqual(second.revision_number, 2)
        rows = list_bpr_pdf_revisions(
            self.connection, "CFTC", "CFTC_BPR_MONTHLY_PDF", date(2026, 10, 1)
        )
        self.assertEqual([row["revision_number"] for row in rows], [1, 2])

    def test_original_bytes_of_each_revision_are_preserved(self):
        first = store_bpr_pdf_artifact(self.connection, submission())
        changed = PDF + b"% changed"
        second = store_bpr_pdf_artifact(self.connection, submission(
            payload=changed, declared_sha256=hashlib.sha256(changed).hexdigest()
        ))
        self.assertEqual(get_bpr_pdf_artifact(self.connection, first.artifact_id)["payload"], PDF)
        self.assertEqual(get_bpr_pdf_artifact(self.connection, second.artifact_id)["payload"], changed)

    def test_hash_mismatch_is_stored_in_quarantine(self):
        result = store_bpr_pdf_artifact(self.connection, submission(declared_sha256="0" * 64))
        row = get_bpr_pdf_artifact(self.connection, result.artifact_id)
        self.assertEqual(row["intake_status"], "QUARANTINED")
        self.assertIn("HASH_MISMATCH", row["quarantine_reasons_json"])

    def test_missing_pdf_signature_is_stored_in_quarantine(self):
        payload = b"not a PDF"
        result = store_bpr_pdf_artifact(self.connection, submission(
            payload=payload, declared_sha256=hashlib.sha256(payload).hexdigest()
        ))
        row = get_bpr_pdf_artifact(self.connection, result.artifact_id)
        self.assertEqual(row["intake_status"], "QUARANTINED")
        self.assertIn("PDF_SIGNATURE_MISSING", row["quarantine_reasons_json"])

    def test_empty_bytes_are_preserved_as_quarantined_artifact(self):
        result = store_bpr_pdf_artifact(self.connection, submission(
            payload=b"", declared_sha256=hashlib.sha256(b"").hexdigest()
        ))
        row = get_bpr_pdf_artifact(self.connection, result.artifact_id)
        self.assertEqual(row["payload"], b"")
        self.assertEqual(row["byte_count"], 0)
        self.assertEqual(row["intake_status"], "QUARANTINED")

    def test_non_bytes_payload_is_rejected_without_writes(self):
        with self.assertRaises(ValueError):
            store_bpr_pdf_artifact(self.connection, submission(payload="not bytes"))
        self.assertEqual(self.count("bpr_pdf_artifact_versions"), 0)
        self.assertEqual(self.count("bpr_pdf_intake_events"), 0)

    def test_dataset_identity_is_separate(self):
        first = store_bpr_pdf_artifact(self.connection, submission())
        second = store_bpr_pdf_artifact(self.connection, submission(dataset_id="OTHER_BPR_DATASET"))
        self.assertNotEqual(first.artifact_id, second.artifact_id)
        self.assertEqual(self.count("bpr_pdf_artifact_versions"), 2)

    def test_artifact_versions_reject_updates_and_deletes(self):
        result = store_bpr_pdf_artifact(self.connection, submission())
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE bpr_pdf_artifact_versions SET filename = 'changed.pdf' WHERE artifact_id = ?",
                (result.artifact_id,),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "DELETE FROM bpr_pdf_artifact_versions WHERE artifact_id = ?",
                (result.artifact_id,),
            )

    def test_intake_events_reject_updates_and_deletes(self):
        store_bpr_pdf_artifact(self.connection, submission())
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute("UPDATE bpr_pdf_intake_events SET disposition = 'DUPLICATE'")
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute("DELETE FROM bpr_pdf_intake_events")

    def test_failed_event_insert_rolls_back_new_artifact_atomically(self):
        self.connection.execute("""
            CREATE TRIGGER reject_bpr_pdf_event
            BEFORE INSERT ON bpr_pdf_intake_events
            BEGIN SELECT RAISE(ABORT, 'forced event failure'); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            store_bpr_pdf_artifact(self.connection, submission())
        self.assertEqual(self.count("bpr_pdf_artifact_versions"), 0)
        self.assertEqual(self.count("bpr_pdf_intake_events"), 0)

    def test_quarantined_artifact_is_never_analysis_or_execution_eligible(self):
        result = store_bpr_pdf_artifact(self.connection, submission(declared_sha256="0" * 64))
        self.assertFalse(result.intake_decision.analysis_eligible)
        self.assertFalse(result.intake_decision.backtest_eligible)
        self.assertFalse(result.intake_decision.execution_eligible)

    def test_accepted_artifact_stays_ineligible_for_analysis_and_execution(self):
        result = store_bpr_pdf_artifact(self.connection, submission())
        self.assertFalse(result.intake_decision.analysis_eligible)
        self.assertFalse(result.intake_decision.backtest_eligible)
        self.assertFalse(result.intake_decision.execution_eligible)


if __name__ == "__main__":
    unittest.main()
