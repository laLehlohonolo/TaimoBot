import hashlib
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app import database
from app.auth import create_session, register_user
from app.database import init_db
from app.institutional_positioning.bpr_pdf_intake import BPRPDFArtifactSubmission
from app.institutional_positioning.bpr_pdf_artifact_store import store_bpr_pdf_artifact
from app.main import app


PDF = b"%PDF-1.7\n% admin review fixture\n"


class BPRPDFReviewApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "bpr-pdf-review.db"
        init_db()
        self.original_admin_emails = os.environ.get("TAIMOBOT_ADMIN_EMAILS")
        os.environ["TAIMOBOT_ADMIN_EMAILS"] = "bpr-admin@taimobot.local"
        admin = register_user("bpr-admin@taimobot.local", "BprAdminPass-2026!")
        participant = register_user("bpr-user@taimobot.local", "BprParticipantPass-2026!")
        self.admin = TestClient(app)
        self.participant = TestClient(app)
        self.admin.headers.update({
            "Authorization": "Bearer " + create_session(admin["user_id"])["access_token"]
        })
        self.participant.headers.update({
            "Authorization": "Bearer " + create_session(participant["user_id"])["access_token"]
        })
        self.artifact_id = self._store_artifact(PDF)

    def tearDown(self):
        self.admin.close()
        self.participant.close()
        if self.original_admin_emails is None:
            os.environ.pop("TAIMOBOT_ADMIN_EMAILS", None)
        else:
            os.environ["TAIMOBOT_ADMIN_EMAILS"] = self.original_admin_emails
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def _store_artifact(self, payload, retrieved_at="2026-11-30T12:00:00+00:00",
                        declared_sha256=None):
        submission = BPRPDFArtifactSubmission(
            source_id="CFTC",
            dataset_id="CFTC_BPR_MONTHLY_PDF",
            report_date=date(2026, 10, 1),
            published_at=datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc),
            retrieved_at=datetime.fromisoformat(retrieved_at),
            source_uri="https://www.cftc.gov/MarketReports/BankParticipationReports/index.htm",
            license_notes="Official public report; preserve source attribution.",
            filename="bpr-october-2026.pdf",
            payload=payload,
            declared_sha256=declared_sha256 or hashlib.sha256(payload).hexdigest(),
        )
        with database.get_connection() as connection:
            return store_bpr_pdf_artifact(connection, submission).artifact_id

    def test_participant_is_denied_list_and_detail(self):
        base = "/admin/brain/bpr-pdf-artifacts"
        self.assertEqual(self.participant.get(base).status_code, 403)
        self.assertEqual(
            self.participant.get(f"{base}/{self.artifact_id}").status_code, 403
        )

    def test_admin_can_list_metadata_without_payload(self):
        response = self.admin.get("/admin/brain/bpr-pdf-artifacts")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["total"], 1)
        self.assertFalse(body["payloads_included"])
        artifact = body["artifacts"][0]
        self.assertEqual(artifact["artifact_id"], self.artifact_id)
        self.assertNotIn("payload", artifact)
        self.assertFalse(artifact["analysis_eligible"])
        self.assertFalse(artifact["backtest_eligible"])
        self.assertFalse(artifact["execution_eligible"])

    def test_admin_can_filter_quarantined_artifacts(self):
        self._store_artifact(b"not a PDF", declared_sha256=hashlib.sha256(b"not a PDF").hexdigest())
        response = self.admin.get(
            "/admin/brain/bpr-pdf-artifacts?status=QUARANTINED"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 1)
        self.assertEqual(
            response.json()["artifacts"][0]["intake_status"], "QUARANTINED"
        )

    def test_detail_includes_revisions_and_events_but_not_bytes(self):
        self._store_artifact(PDF, "2026-11-30T12:05:00+00:00")
        revised = PDF + b"% source revision\n"
        self._store_artifact(
            revised, "2026-12-01T12:00:00+00:00",
            hashlib.sha256(revised).hexdigest(),
        )
        response = self.admin.get(
            f"/admin/brain/bpr-pdf-artifacts/{self.artifact_id}"
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body["payload_included"])
        self.assertNotIn("payload", body["artifact"])
        self.assertEqual([r["revision_number"] for r in body["revisions"]], [1, 2])
        self.assertEqual(len(body["intake_events"]), 2)
        self.assertNotIn("payload", body["intake_events"][0]["envelope"])
        self.assertFalse(body["analysis_eligible"])
        self.assertFalse(body["backtest_eligible"])
        self.assertFalse(body["execution_eligible"])

    def test_detail_includes_admin_review_decision_history(self):
        decision_response = self.admin.post(
            f"/admin/brain/bpr-pdf-artifacts/{self.artifact_id}/review-decisions",
            json={
                "decision": "SOURCE_CORRECTION_REQUIRED",
                "rationale": "The publication metadata needs source confirmation.",
            },
        )
        self.assertEqual(decision_response.status_code, 201)
        response = self.admin.get(
            f"/admin/brain/bpr-pdf-artifacts/{self.artifact_id}"
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["review_only"])
        self.assertEqual(len(body["review_decisions"]), 1)
        decision = body["review_decisions"][0]
        self.assertEqual(decision["decision"], "SOURCE_CORRECTION_REQUIRED")
        self.assertEqual(
            decision["actor_email"], "bpr-admin@taimobot.local"
        )
        self.assertFalse(decision["analysis_eligible"])
        self.assertFalse(decision["backtest_eligible"])
        self.assertFalse(decision["execution_eligible"])
        self.assertFalse(decision["release_authorized"])
        self.assertNotIn("payload", body)
        self.assertNotIn("payload", body["artifact"])

    def test_unknown_artifact_returns_404(self):
        response = self.admin.get("/admin/brain/bpr-pdf-artifacts/not-a-real-artifact")
        self.assertEqual(response.status_code, 404)

    def test_list_pagination_and_invalid_status_are_bounded(self):
        response = self.admin.get("/admin/brain/bpr-pdf-artifacts?limit=1&offset=0")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["limit"], 1)
        self.assertEqual(
            self.admin.get("/admin/brain/bpr-pdf-artifacts?limit=201").status_code,
            422,
        )
        self.assertEqual(
            self.admin.get("/admin/brain/bpr-pdf-artifacts?status=APPROVED").status_code,
            422,
        )


if __name__ == "__main__":
    unittest.main()
