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


class RawCotArtifactReviewApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "raw-cot-review.db"
        init_db()
        self.original_admin_emails = os.environ.get("TAIMOBOT_ADMIN_EMAILS")
        os.environ["TAIMOBOT_ADMIN_EMAILS"] = "cot-admin@taimobot.local"
        admin = register_user("cot-admin@taimobot.local", "CotAdminPass-2026!")
        participant = register_user("cot-user@taimobot.local", "CotParticipantPass-2026!")
        self.admin = TestClient(app)
        self.participant = TestClient(app)
        self.admin.headers.update({
            "Authorization": "Bearer " + create_session(admin["user_id"])["access_token"]
        })
        self.participant.headers.update({
            "Authorization": "Bearer " + create_session(participant["user_id"])["access_token"]
        })
        self.artifact_id = self._store_artifact(b"raw COT report bytes")

    def tearDown(self):
        self.admin.close()
        self.participant.close()
        if self.original_admin_emails is None:
            os.environ.pop("TAIMOBOT_ADMIN_EMAILS", None)
        else:
            os.environ["TAIMOBOT_ADMIN_EMAILS"] = self.original_admin_emails
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def _store_artifact(self, payload, retrieved_at="2026-11-30T12:00:00+00:00"):
        submission = RawArtifactSubmission(
            source_id="CFTC",
            dataset_id="COT_FUTURES",
            report_family=ReportFamily.LEGACY,
            report_date=date(2026, 11, 24),
            published_at=datetime(2026, 11, 27, 15, 30, tzinfo=timezone.utc),
            retrieved_at=datetime.fromisoformat(retrieved_at),
            source_updated_at=None,
            schema_version="2026.1",
            source_uri="https://www.cftc.gov/example/cot.csv",
            license_notes="Public government data; source attribution retained.",
            payload=payload,
            declared_sha256=hashlib.sha256(payload).hexdigest(),
        )
        with database.get_connection() as connection:
            result = store_raw_artifact(connection, submission)
        return result.artifact_id

    def test_participant_is_denied_list_and_detail(self):
        base = "/admin/brain/raw-cot-artifacts"
        self.assertEqual(self.participant.get(base).status_code, 403)
        self.assertEqual(
            self.participant.get(f"{base}/{self.artifact_id}").status_code, 403
        )

    def test_admin_can_list_metadata_without_payload(self):
        response = self.admin.get("/admin/brain/raw-cot-artifacts")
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
        self._store_artifact(b"mismatched hash payload")
        with database.get_connection() as connection:
            connection.execute(
                """
                UPDATE raw_cot_artifact_versions
                SET intake_status = 'QUARANTINED'
                WHERE computed_sha256 = ?
                """,
                (hashlib.sha256(b"mismatched hash payload").hexdigest(),),
            )
        response = self.admin.get(
            "/admin/brain/raw-cot-artifacts?status=QUARANTINED"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 1)
        self.assertEqual(
            response.json()["artifacts"][0]["intake_status"], "QUARANTINED"
        )

    def test_detail_includes_revision_and_event_history_but_not_bytes(self):
        self._store_artifact(b"raw COT report bytes", "2026-11-30T12:05:00+00:00")
        self._store_artifact(b"revised raw COT report bytes")
        response = self.admin.get(
            f"/admin/brain/raw-cot-artifacts/{self.artifact_id}"
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body["payload_included"])
        self.assertNotIn("payload", body["artifact"])
        self.assertEqual([row["revision_number"] for row in body["revisions"]], [1, 2])
        self.assertEqual(len(body["intake_events"]), 2)
        self.assertNotIn("payload", body["intake_events"][0]["envelope"])
        self.assertFalse(body["analysis_eligible"])
        self.assertFalse(body["backtest_eligible"])
        self.assertFalse(body["execution_eligible"])

    def test_unknown_artifact_returns_404(self):
        response = self.admin.get(
            "/admin/brain/raw-cot-artifacts/not-a-real-artifact"
        )
        self.assertEqual(response.status_code, 404)

    def test_list_pagination_and_invalid_status_are_bounded(self):
        response = self.admin.get("/admin/brain/raw-cot-artifacts?limit=1&offset=0")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["limit"], 1)
        self.assertEqual(
            self.admin.get("/admin/brain/raw-cot-artifacts?limit=201").status_code,
            422,
        )
        self.assertEqual(
            self.admin.get("/admin/brain/raw-cot-artifacts?status=APPROVED").status_code,
            422,
        )


if __name__ == "__main__":
    unittest.main()
