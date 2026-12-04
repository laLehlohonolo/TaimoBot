import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import database
from app.auth import create_session, register_user
from app.database import init_db
from app.execution import create_paper_account, open_paper_trade
from app.main import app


class AccountExecutionEventApiTests(unittest.TestCase):
    def setUp(self):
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
        self.assertEqual(response.status_code, 403)

    def test_execution_event_history_requires_authentication(self):
        response = TestClient(app).get("/accounts/EVENT-API-OWNER/execution-events")
        self.assertEqual(response.status_code, 401)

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
