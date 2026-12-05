import unittest
from app.persistence_engine import create_database_engine
from app.strategy_knowledge_repository import StrategyKnowledgeRepository

class StrategyKnowledgeRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_database_engine("sqlite+pysqlite:///:memory:")
        self.repository=StrategyKnowledgeRepository(self.engine)
        self.repository.create_schema_for_tests()
    def tearDown(self):
        self.engine.dispose()
    @staticmethod
    def payload(name="Research idea"):
        return {"name":name,"category":"SESSION","description":"A proposed strategy for controlled evaluation.",
            "entry_logic":"Wait for objective confirmation and a defined invalidation.",
            "exit_logic":"Exit at the planned target or thesis invalidation.",
            "risk_notes":"Include spread, commission, swap and slippage in evaluation."}
    def test_create_returns_unvalidated_user_owned_record(self):
        item=self.repository.create_for_user("user-a",self.payload())
        self.assertEqual(item["owner_user_id"],"user-a")
        self.assertEqual(item["provenance"],"USER_SUBMITTED")
        self.assertEqual(item["evidence_status"],"UNVALIDATED")
    def test_user_lists_only_builtin_and_own_records(self):
        self.repository.create_for_user("user-a",self.payload("Private A"))
        self.repository.create_for_user("user-b",self.payload("Private B"))
        self.assertEqual([x["name"] for x in self.repository.list_for_user("user-a")["strategies"]],["Private A"])
    def test_other_user_cannot_read_private_record(self):
        item=self.repository.create_for_user("user-a",self.payload())
        self.assertIsNone(self.repository.get_for_user(item["strategy_id"],"user-b"))
    def test_owner_can_read_private_record(self):
        item=self.repository.create_for_user("user-a",self.payload())
        self.assertEqual(self.repository.get_for_user(item["strategy_id"],"user-a")["strategy_id"],item["strategy_id"])
    def test_missing_record_returns_none(self):
        self.assertIsNone(self.repository.get_for_user("missing","user-a"))

if __name__=="__main__":
    unittest.main()
