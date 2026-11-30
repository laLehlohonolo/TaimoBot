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
from app.institutional_positioning.contracts import ReportFamily
from app.institutional_positioning.raw_intake import RawArtifactSubmission
from app.institutional_positioning.raw_artifact_store import store_raw_artifact
from app.main import app


class RawCotReviewDecisionApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "raw-cot-review-decisions.db"
        init_db()
        self.original_admin_emails = os.environ.get("TAIMOBOT_ADMIN_EMAILS")
        os.environ["TAIMOBOT_ADMIN_EMAILS"] = "review-admin@taimobot.local"
        admin = register_user("review-admin@taimobot.local", "ReviewAdminPass-2026!")
        participant = register_user("review-user@taimobot.local", "ReviewUserPass-2026!")
        self.admin = TestClient(app)
        self.participant = TestClient(app)
        self.admin.headers.update({
            "Authorization": "Bearer " + create_session(admin["user_id"])["access_token"]
        })
        self.participant.headers.update({
            "Authorization": "Bearer " + create_session(participant["user_id"])["access_token"]
        })
        payload = b"immutable source artifact for review"
        submission = RawArtifactSubmission(
            source_id="CFTC",
            dataset_id="COT_FUTURES",
            report_family=ReportFamily.LEGACY,
            report_date=date(2026, 11, 24),
            published_at=datetime(2026, 11, 27, 15, 30, tzinfo=timezone.utc),
            retrieved_at=datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc),
            source_updated_at=None,
            schema_version="2026.1",
            source_uri="https://www.cftc.gov/example/cot.csv",
            license_notes="Public government data; source attribution retained.",
            payload=payload,
            declared_sha256=hashlib.sha256(payload).hexdigest(),
        )
        with database.get_connection() as connection:
            self.artifact_id = store_raw_artifact(connection, submission).artifact_id

    def tearDown(self):
        self.admin.close()
        self.participant.close()
        if self.original_admin_emails is None:
            os.environ.pop("TAIMOBOT_ADMIN_EMAILS", None)
        else:
            os.environ["TAIMOBOT_ADMIN_EMAILS"] = self.original_admin_emails
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_admin_can_append_review_decision_and_read_ledger(self):
        base = f"/admin/brain/raw-cot-artifacts/{self.artifact_id}/review-decisions"
        response = self.admin.post(base, json={
            "decision": "SOURCE_CORRECTION_REQUIRED",
            "rationale": "Published source metadata needs correction before review can proceed.",
        })
        self.assertEqual(response.status_code, 201)
        item = response.json()
        self.assertEqual(item["decision"], "SOURCE_CORRECTION_REQUIRED")
        self.assertFalse(item["analysis_eligible"])
        self.assertFalse(item["backtest_eligible"])
        self.assertFalse(item["execution_eligible"])

        history = self.admin.get(base)
        self.assertEqual(history.status_code, 200)
        self.assertEqual(len(history.json()["decisions"]), 1)
        self.assertEqual(history.json()["decisions"][0]["actor_email"], "review-admin@taimobot.local")

    def test_participant_cannot_append_or_read_review_decisions(self):
        base = f"/admin/brain/raw-cot-artifacts/{self.artifact_id}/review-decisions"
        payload = {"decision": "ACKNOWLEDGED", "rationale": "Reviewed source record."}
        self.assertEqual(self.participant.post(base, json=payload).status_code, 403)
        self.assertEqual(self.participant.get(base).status_code, 403)

    def test_invalid_decision_and_short_rationale_are_rejected(self):
        base = f"/admin/brain/raw-cot-artifacts/{self.artifact_id}/review-decisions"
        self.assertEqual(self.admin.post(base, json={
            "decision": "APPROVED_FOR_ANALYSIS",
            "rationale": "This must never authorize analysis.",
        }).status_code, 422)
        self.assertEqual(self.admin.post(base, json={
            "decision": "ACKNOWLEDGED",
            "rationale": "Too short",
        }).status_code, 422)

    def test_unknown_artifact_returns_404(self):
        response = self.admin.post(
            "/admin/brain/raw-cot-artifacts/missing/review-decisions",
            json={"decision": "REJECTED", "rationale": "Artifact cannot be verified."},
        )
        self.assertEqual(response.status_code, 404)

    def test_decisions_are_append_only_and_do_not_change_artifact_eligibility(self):
        base = f"/admin/brain/raw-cot-artifacts/{self.artifact_id}/review-decisions"
        self.admin.post(base, json={
            "decision": "ACKNOWLEDGED",
            "rationale": "Metadata was inspected and recorded.",
        })
        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT decision_id FROM raw_cot_review_decisions"
            ).fetchone()
            with self.assertRaises(Exception):
                connection.execute(
                    "UPDATE raw_cot_review_decisions SET rationale = 'changed rationale' WHERE decision_id = ?",
                    (row["decision_id"],),
                )
            with self.assertRaises(Exception):
                connection.execute(
                    "DELETE FROM raw_cot_review_decisions WHERE decision_id = ?",
                    (row["decision_id"],),
                )
            artifact = connection.execute(
                "SELECT intake_status FROM raw_cot_artifact_versions WHERE artifact_id = ?",
                (self.artifact_id,),
            ).fetchone()
        self.assertEqual(artifact["intake_status"], "ACCEPTED_FOR_QUARANTINED_STORAGE")


if __name__ == "__main__":
    unittest.main()
