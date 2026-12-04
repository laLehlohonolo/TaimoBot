import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from fastapi.testclient import TestClient

from app import database, safety
from app.auth import create_session, register_user
from app.database import init_db
from app.execution import create_paper_account, open_paper_trade
from app.event_ledger import append_execution_event
from app.main import app


class AccountExecutionEventApiTests(unittest.TestCase):
    def setUp(self):
        maintenance_patch = patch.object(safety, "is_maintenance_window", return_value=False)
        maintenance_patch.start()
        self.addCleanup(maintenance_patch.stop)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "execution-events-api.db"
        init_db()

        self.owner = register_user("event-owner@example.test", "StrongPassphrase123!")
        self.other = register_user("event-other@example.test", "StrongPassphrase456!")
        self.owner_client = TestClient(app)
        self.other_client = TestClient(app)
        self.owner_client.headers.update({
            "Authorization": "Bearer " + create_session(self.owner["user_id"])["access_token"]
        })
        self.other_client.headers.update({
            "Authorization": "Bearer " + create_session(self.other["user_id"])["access_token"]
        })

        create_paper_account("EVENT-API-OWNER", 10000, owner_user_id=self.owner["user_id"])
        create_paper_account("EVENT-API-OTHER", 10000, owner_user_id=self.other["user_id"])
        opened = open_paper_trade(
            "EVENT-API-OWNER", "EVENT-API-ORDER-001", "BUY", 4000, 3990
        )
        self.trade_id = opened["trade_id"]

    def tearDown(self):
        self.owner_client.close()
        self.other_client.close()
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_owner_can_read_ordered_account_events(self):
        response = self.owner_client.get("/accounts/EVENT-API-OWNER/execution-events")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["account_id"], "EVENT-API-OWNER")
        self.assertEqual(body["mode"], "paper_trading")
        self.assertEqual(body["count"], 3)
        self.assertEqual(
            [event["event_type"] for event in body["events"]],
            ["ORDER_ACCEPTED", "RISK_APPROVED", "POSITION_OPENED"],
        )
        self.assertTrue(all(event["account_id"] == "EVENT-API-OWNER" for event in body["events"]))
        self.assertEqual(body["events"][-1]["trade_id"], self.trade_id)

    def test_participant_cannot_read_another_users_execution_events(self):
        response = self.other_client.get("/accounts/EVENT-API-OWNER/execution-events")
        self.assertEqual(response.status_code, 404)

    def test_execution_event_history_requires_authentication(self):
        response = TestClient(app).get("/accounts/EVENT-API-OWNER/execution-events")
        self.assertEqual(response.status_code, 401)

    def test_cursor_pagination_returns_older_pages_without_overlap(self):
        for index in range(2):
            from app.database import get_connection
            with get_connection() as connection:
                append_execution_event(
                    connection,
                    "ORDER_ACCEPTED",
                    "EVENT-API-OWNER",
                    {"page_test_index": index},
                )

        first = self.owner_client.get(
            "/accounts/EVENT-API-OWNER/execution-events?limit=2"
        )
        self.assertEqual(first.status_code, 200)
        first_body = first.json()
        self.assertEqual(first_body["count"], 2)
        self.assertTrue(first_body["has_more"])
        first_sequences = [event["sequence"] for event in first_body["events"]]
        self.assertEqual(first_sequences, sorted(first_sequences))
        self.assertEqual(first_body["next_before_sequence"], first_sequences[0])

        second = self.owner_client.get(
            "/accounts/EVENT-API-OWNER/execution-events",
            params={"limit": 2, "before_sequence": first_body["next_before_sequence"]},
        )
        self.assertEqual(second.status_code, 200)
        second_body = second.json()
        second_sequences = [event["sequence"] for event in second_body["events"]]
        self.assertTrue(all(sequence < first_sequences[0] for sequence in second_sequences))
        self.assertEqual(second_sequences, sorted(second_sequences))
        self.assertTrue(second_body["has_more"])

        third = self.owner_client.get(
            "/accounts/EVENT-API-OWNER/execution-events",
            params={"limit": 2, "before_sequence": second_body["next_before_sequence"]},
        )
        self.assertEqual(third.status_code, 200)
        third_body = third.json()
        self.assertFalse(third_body["has_more"])
        all_sequences = second_sequences + [event["sequence"] for event in third_body["events"]]
        self.assertEqual(len(all_sequences), len(set(all_sequences)))
        self.assertEqual(sorted(first_sequences + all_sequences), [1, 2, 3, 4, 5])

    def test_cursor_must_be_positive(self):
        response = self.owner_client.get(
            "/accounts/EVENT-API-OWNER/execution-events?before_sequence=0"
        )
        self.assertEqual(response.status_code, 400)

    def test_limit_is_bounded_and_invalid_values_are_rejected(self):
        response = self.owner_client.get(
            "/accounts/EVENT-API-OWNER/execution-events?limit=1"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)

        invalid = self.owner_client.get(
            "/accounts/EVENT-API-OWNER/execution-events?limit=1001"
        )
        self.assertEqual(invalid.status_code, 400)


if __name__ == "__main__":
    unittest.main()
