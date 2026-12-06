"""Contract tests for the staged SQLAlchemy schema mapping."""
import tempfile
import unittest
from pathlib import Path

from app import database
from app.schema_metadata import EXPECTED_TABLE_NAMES, metadata


class SQLAlchemySchemaMetadataTests(unittest.TestCase):
    def test_metadata_contains_exact_captured_table_inventory(self):
        self.assertEqual(set(metadata.tables), EXPECTED_TABLE_NAMES)
        self.assertEqual(len(metadata.tables), 14)

    def test_metadata_columns_match_fresh_initialized_sqlite_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            original_path = database.DB_PATH
            database.DB_PATH = Path(directory) / "schema-parity.sqlite3"
            try:
                database.init_db()
                with database.get_connection() as connection:
                    actual_names = {
                        row["name"] for row in connection.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        )
                    }
                    self.assertEqual(actual_names, EXPECTED_TABLE_NAMES)

                    for table_name, table in metadata.tables.items():
                        actual_columns = [
                            row["name"] for row in connection.execute(
                                f'PRAGMA table_info("{table_name}")'
                            )
                        ]
                        self.assertEqual(
                            actual_columns,
                            list(table.columns.keys()),
                            f"Column inventory differs for {table_name}",
                        )
            finally:
                database.DB_PATH = original_path

    def test_metadata_declares_all_captured_foreign_key_relationships(self):
        foreign_keys = {
            (
                table.name,
                element.parent.name,
                element.column.table.name,
                element.column.name,
                element.ondelete,
            )
            for table in metadata.tables.values()
            for constraint in table.foreign_key_constraints
            for element in constraint.elements
        }
        self.assertEqual(len(foreign_keys), 13)
        self.assertIn(
            ("participant_milestones", "user_id", "users", "user_id", "CASCADE"),
            foreign_keys,
        )
        self.assertIn(
            ("strategy_knowledge", "owner_user_id", "users", "user_id", "CASCADE"),
            foreign_keys,
        )

    def test_metadata_declares_all_twelve_named_indexes(self):
        named_indexes = {
            index.name
            for table in metadata.tables.values()
            for index in table.indexes
        }
        self.assertEqual(len(named_indexes), 12)
        self.assertIn("idx_trades_account", named_indexes)
        self.assertIn("idx_copy_relationships_follower", named_indexes)


if __name__ == "__main__":
    unittest.main()
