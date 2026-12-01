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


PDF = b"%PDF-1.7\\n% BPR review decision fixture\\n"


class BPRPDFReviewDecisionApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "bpr-pdf-review-decisions.db"
        init_db()
        self.original_admin_emails = os.environ.get("TAIMOBOT_ADMIN_EMAILS")
        os.environ["TAIMOBOT_ADMIN_EMAILS"] = "decision-admin@taimobot.local"
        admin = register_user("decision-admin@taimobot.local", "DecisionAdminPass-2026!")
        participant = register_user("decision-user@taimobot.local", "DecisionUserPass-2026!")
        self.admin = TestClient(app)
        self.participant = TestClient(app)
        self.admin.headers.update({
            "Authorization": "Bearer " + create_session(admin["user_id"])["access_token"]
        })
        self.participant.headers.update({
            "Authorization": "Bearer " + create_session(participant["user_id"])["access_token"]
        })
        self.artifact_id = self._store_artifact()

    def tearDown(self):
        self.admin.close()
        self.participant.close()
        if self.original_admin_emails is None:
            os.environ.pop("TAIMOBOT_ADMIN_EMAILS", None)
        else:
            os.environ["TAIMOBOT_ADMIN_EMAILS"] = self.original_admin_emails
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def _store_artifact(self, report_date=date(2026, 10, 1)):
        payload = PDF
        submission = BPRPDFArtifactSubmission(
            source_id="CFTC",
            dataset_id="CFTC_BPR_MONTHLY_PDF",
            report_date=report_date,
            published_at=datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc),
            retrieved_at=datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc),
            source_uri="https://www.cftc.gov/MarketReports/BankParticipationReports/index.htm",
            license_notes="Official public report; preserve source attribution.",
            filename=f"bpr-{report_date.isoformat()}.pdf",
            payload=payload,
            declared_sha256=hashlib.sha256(payload).hexdigest(),
        )
        with database.get_connection() as connection:
            return store_bpr_pdf_artifact(connection, submission).artifact_id

    @property
    def endpoint(self):
        return f"/admin/brain/bpr-pdf-artifacts/{self.artifact_id}/review-decisions"

    def test_admin_can_append_and_read_each_supported_disposition(self):
        decisions = [
            "ACKNOWLEDGED", "REJECTED",
            "SOURCE_CORRECTION_REQUIRED", "ESCALATED",
        ]
        for decision in decisions:
            response = self.admin.post(self.endpoint, json={
                "decision": decision,
                "rationale": "Reviewed the source record and documented the disposition.",
            })
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.json()["decision"], decision)
            self.assertFalse(response.json()["analysis_eligible"])
            self.assertFalse(response.json()["backtest_eligible"])
            self.assertFalse(response.json()["execution_eligible"])
            self.assertFalse(response.json()["release_authorized"])

        history = self.admin.get(self.endpoint)
        self.assertEqual(history.status_code, 200)
        self.assertEqual(
            [item["decision"] for item in history.json()["decisions"]],
            decisions,
        )
        self.assertTrue(history.json()["review_only"])
        self.assertEqual(
            history.json()["decisions"][0]["actor_email"],
            "decision-admin@taimobot.local",
        )

    def test_review_decision_history_is_bounded_and_paginates_stably(self):
        for index in range(5):
            response = self.admin.post(self.endpoint, json={
                "decision": "ACKNOWLEDGED" if index % 2 == 0 else "ESCALATED",
                "rationale": f"Recorded review disposition number {index}.",
            })
            self.assertEqual(response.status_code, 201, response.text)

        first = self.admin.get(self.endpoint, params={"limit": 2, "offset": 0})
        second = self.admin.get(self.endpoint, params={"limit": 2, "offset": 2})
        last = self.admin.get(self.endpoint, params={"limit": 2, "offset": 4})

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(last.status_code, 200)
        self.assertEqual(first.json()["total"], 5)
        self.assertEqual(first.json()["limit"], 2)
        self.assertEqual(first.json()["offset"], 0)
        self.assertEqual(len(first.json()["decisions"]), 2)
        self.assertEqual(len(second.json()["decisions"]), 2)
        self.assertEqual(len(last.json()["decisions"]), 1)

        decision_ids = [
            item["decision_id"]
            for page in (first, second, last)
            for item in page.json()["decisions"]
        ]
        self.assertEqual(len(decision_ids), len(set(decision_ids)))
        self.assertTrue(all(
            item["analysis_eligible"] is False
            and item["backtest_eligible"] is False
            and item["execution_eligible"] is False
            and item["release_authorized"] is False
            for page in (first, second, last)
            for item in page.json()["decisions"]
        ))
        self.assertFalse(first.json()["payloads_included"])

    def test_review_decision_history_rejects_out_of_range_pagination(self):
        self.assertEqual(
            self.admin.get(self.endpoint, params={"limit": 0}).status_code,
            422,
        )
        self.assertEqual(
            self.admin.get(self.endpoint, params={"limit": 201}).status_code,
            422,
        )
        self.assertEqual(
            self.admin.get(self.endpoint, params={"offset": -1}).status_code,
            422,
        )


    def test_cursor_pagination_excludes_decisions_appended_after_first_page(self):
        for index in range(5):
            response = self.admin.post(self.endpoint, json={
                "decision": "ACKNOWLEDGED",
                "rationale": f"Original snapshot decision number {index}.",
            })
            self.assertEqual(response.status_code, 201, response.text)

        first = self.admin.get(self.endpoint, params={"limit": 2})
        self.assertEqual(first.status_code, 200)
        self.assertIsNotNone(first.json()["next_cursor"])

        appended = self.admin.post(self.endpoint, json={
            "decision": "ESCALATED",
            "rationale": "Added after the first page snapshot was created.",
        })
        self.assertEqual(appended.status_code, 201)

        second = self.admin.get(
            self.endpoint,
            params={"limit": 2, "cursor": first.json()["next_cursor"]},
        )
        self.assertEqual(second.status_code, 200)
        self.assertIsNotNone(second.json()["next_cursor"])
        third = self.admin.get(
            self.endpoint,
            params={"limit": 2, "cursor": second.json()["next_cursor"]},
        )
        self.assertEqual(third.status_code, 200)
        self.assertIsNone(third.json()["next_cursor"])

        traversed = [
            item["decision_id"]
            for page in (first, second, third)
            for item in page.json()["decisions"]
        ]
        self.assertEqual(len(traversed), 5)
        self.assertEqual(len(traversed), len(set(traversed)))
        self.assertNotIn(appended.json()["decision_id"], traversed)
        self.assertEqual(first.json()["total"], 5)
        self.assertEqual(second.json()["total"], 5)
        self.assertEqual(third.json()["total"], 5)

    def test_cursor_pagination_rejects_invalid_or_mixed_cursor(self):
        invalid = self.admin.get(self.endpoint, params={"cursor": "not-a-valid-cursor"})
        self.assertEqual(invalid.status_code, 422)
        mixed = self.admin.get(
            self.endpoint,
            params={"cursor": "not-a-valid-cursor", "offset": 1},
        )
        self.assertEqual(mixed.status_code, 422)


    def test_cursor_is_bound_to_the_artifact_and_rejects_cross_artifact_reuse(self):
        for index in range(3):
            response = self.admin.post(self.endpoint, json={
                "decision": "ACKNOWLEDGED",
                "rationale": f"Artifact-bound cursor fixture decision {index}.",
            })
            self.assertEqual(response.status_code, 201, response.text)

        first = self.admin.get(self.endpoint, params={"limit": 1})
        self.assertEqual(first.status_code, 200)
        cursor = first.json()["next_cursor"]
        self.assertIsNotNone(cursor)

        other_artifact_id = self._store_artifact(date(2026, 9, 1))
        other_endpoint = (
            f"/admin/brain/bpr-pdf-artifacts/{other_artifact_id}/review-decisions"
        )
        response = self.admin.get(
            other_endpoint, params={"limit": 1, "cursor": cursor}
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"], "Invalid review-history cursor."
        )

    def test_participant_cannot_append_or_read_decisions(self):
        payload = {
            "decision": "ACKNOWLEDGED",
            "rationale": "Reviewed the source record carefully.",
        }
        self.assertEqual(self.participant.post(self.endpoint, json=payload).status_code, 403)
        self.assertEqual(self.participant.get(self.endpoint).status_code, 403)

    def test_unknown_decision_and_short_rationale_are_rejected(self):
        self.assertEqual(self.admin.post(self.endpoint, json={
            "decision": "APPROVED_FOR_ANALYSIS",
            "rationale": "This must never authorize analysis.",
        }).status_code, 422)
        self.assertEqual(self.admin.post(self.endpoint, json={
            "decision": "ACKNOWLEDGED",
            "rationale": "Too short",
        }).status_code, 422)

    def test_unknown_artifact_returns_404(self):
        url = "/admin/brain/bpr-pdf-artifacts/missing/review-decisions"
        payload = {
            "decision": "REJECTED",
            "rationale": "Artifact source cannot be verified.",
        }
        self.assertEqual(self.admin.post(url, json=payload).status_code, 404)
        self.assertEqual(self.admin.get(url).status_code, 404)

    def test_decisions_are_append_only_and_do_not_change_artifact_state(self):
        response = self.admin.post(self.endpoint, json={
            "decision": "ACKNOWLEDGED",
            "rationale": "Metadata was inspected and recorded.",
        })
        self.assertEqual(response.status_code, 201)
        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT decision_id FROM bpr_pdf_review_decisions"
            ).fetchone()
            with self.assertRaises(Exception):
                connection.execute(
                    "UPDATE bpr_pdf_review_decisions SET rationale = 'changed rationale' WHERE decision_id = ?",
                    (row["decision_id"],),
                )
            with self.assertRaises(Exception):
                connection.execute(
                    "DELETE FROM bpr_pdf_review_decisions WHERE decision_id = ?",
                    (row["decision_id"],),
                )
            artifact = connection.execute(
                "SELECT intake_status FROM bpr_pdf_artifact_versions WHERE artifact_id = ?",
                (self.artifact_id,),
            ).fetchone()
        self.assertEqual(artifact["intake_status"], "ACCEPTED_FOR_QUARANTINE")

    def test_decision_table_has_foreign_keys_to_artifact_and_actor(self):
        with database.get_connection() as connection:
            foreign_keys = connection.execute(
                "PRAGMA foreign_key_list(bpr_pdf_review_decisions)"
            ).fetchall()
        targets = {row["table"] for row in foreign_keys}
        self.assertEqual(targets, {"bpr_pdf_artifact_versions", "users"})


if __name__ == "__main__":
    unittest.main()
