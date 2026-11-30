import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import database
from app.database import init_db
from app.main import app


class StrategyKnowledgeApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        self.original_admin_emails = os.environ.get("TAIMOBOT_ADMIN_EMAILS")
        os.environ["TAIMOBOT_ADMIN_EMAILS"] = "strategy-admin@example.com"
        database.DB_PATH = Path(self.temp_dir.name) / "strategies.db"
        init_db()
        self.client = TestClient(app)
        self.user_token = self._register_and_login(
            "strategy-owner@example.com", "StrategyOwnerPassphrase2026!"
        )
        self.other_token = self._register_and_login(
            "strategy-other@example.com", "StrategyOtherPassphrase2026!"
        )
        self.admin_token = self._register_and_login(
            "strategy-admin@example.com", "StrategyAdminPassphrase2026!"
        )

    def tearDown(self):
        self.client.close()
        database.DB_PATH = self.original_db_path
        if self.original_admin_emails is None:
            os.environ.pop("TAIMOBOT_ADMIN_EMAILS", None)
        else:
            os.environ["TAIMOBOT_ADMIN_EMAILS"] = self.original_admin_emails
        self.temp_dir.cleanup()

    def _register_and_login(self, email, password):
        registered = self.client.post(
            "/auth/register",
            json={"email": email, "password": password}
        )
        self.assertEqual(registered.status_code, 200)
        login = self.client.post(
            "/auth/login",
            json={"email": email, "password": password}
        )
        self.assertEqual(login.status_code, 200)
        return login.json()["access_token"]

    @staticmethod
    def headers(token):
        return {"Authorization": "Bearer " + token}

    @staticmethod
    def strategy_payload():
        return {
            "name": "London session pullback",
            "category": "SESSION",
            "description": "A proposed pullback technique awaiting controlled evaluation.",
            "entry_logic": "Wait for a defined session trend and a confirmed pullback.",
            "exit_logic": "Exit at the planned target or when the setup is invalidated.",
            "risk_notes": "Validate spread, slippage and stop distance before paper testing."
        }

    def test_strategy_library_requires_authentication(self):
        response = self.client.get("/strategies")
        self.assertEqual(response.status_code, 401)

    def test_participants_cannot_list_submit_or_read_strategy_research(self):
        listing = self.client.get(
            "/strategies", headers=self.headers(self.user_token)
        )
        self.assertEqual(listing.status_code, 403)

        submitted = self.client.post(
            "/strategies",
            headers=self.headers(self.user_token),
            json=self.strategy_payload()
        )
        self.assertEqual(submitted.status_code, 403)

        hidden = self.client.get(
            "/strategies/strat_nonexistent",
            headers=self.headers(self.user_token)
        )
        self.assertEqual(hidden.status_code, 403)

    def test_admin_can_view_builtin_references_and_they_remain_unvalidated(self):
        response = self.client.get(
            "/strategies", headers=self.headers(self.admin_token)
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertGreaterEqual(payload["count"], 10)
        self.assertTrue(
            any(item["name"] == "Scalping" for item in payload["strategies"])
        )
        self.assertTrue(
            all(item["evidence_status"] == "UNVALIDATED"
                for item in payload["strategies"])
        )
        self.assertTrue(
            all(item["provenance"] == "BUILTIN_REFERENCE"
                for item in payload["strategies"] if item["owner_user_id"] is None)
        )

    def test_admin_can_add_research_but_it_is_not_validated_or_activated(self):
        response = self.client.post(
            "/strategies",
            headers=self.headers(self.admin_token),
            json=self.strategy_payload()
        )
        self.assertEqual(response.status_code, 200)
        strategy = response.json()
        self.assertEqual(strategy["evidence_status"], "UNVALIDATED")
        self.assertEqual(strategy["provenance"], "ADMIN_RESEARCH")
        admin_user = self.client.get(
            "/auth/me", headers=self.headers(self.admin_token)
        ).json()
        self.assertEqual(strategy["owner_user_id"], admin_user["user_id"])
        self.assertNotIn("active", strategy)
        self.assertNotIn("execution_enabled", strategy)

        detail = self.client.get(
            "/strategies/" + strategy["strategy_id"],
            headers=self.headers(self.admin_token)
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["strategy_id"], strategy["strategy_id"])

    def test_admin_library_includes_legacy_user_submissions(self):
        owner = self.client.get(
            "/auth/me", headers=self.headers(self.user_token)
        ).json()
        with database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO strategy_knowledge (
                    strategy_id, owner_user_id, name, category, description,
                    entry_logic, exit_logic, risk_notes, provenance, evidence_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "strat_legacy_private_note", owner["user_id"],
                    "Legacy private idea", "MOMENTUM",
                    "A historical participant-submitted research note.",
                    "Require a confirmed momentum shift and defined invalidation.",
                    "Close at the predefined target or thesis invalidation.",
                    "Keep total account risk within the hard one percent limit.",
                    "USER_SUBMITTED", "UNVALIDATED"
                )
            )

        admin_library = self.client.get(
            "/strategies", headers=self.headers(self.admin_token)
        ).json()
        self.assertTrue(any(
            item["strategy_id"] == "strat_legacy_private_note"
            for item in admin_library["strategies"]
        ))
        participant_access = self.client.get(
            "/strategies/strat_legacy_private_note",
            headers=self.headers(self.user_token)
        )
        self.assertEqual(participant_access.status_code, 403)

    def test_invalid_strategy_payload_is_rejected_for_admin(self):
        response = self.client.post(
            "/strategies",
            headers=self.headers(self.admin_token),
            json={
                "name": "X",
                "category": "not valid",
                "description": "short",
                "entry_logic": "short",
                "exit_logic": "short",
                "risk_notes": "short"
            }
        )
        self.assertEqual(response.status_code, 422)

    def test_reference_seeding_is_idempotent(self):
        with database.get_connection() as connection:
            before = connection.execute(
                "SELECT COUNT(*) AS total FROM strategy_knowledge"
            ).fetchone()["total"]
        init_db()
        with database.get_connection() as connection:
            after = connection.execute(
                "SELECT COUNT(*) AS total FROM strategy_knowledge"
            ).fetchone()["total"]
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
