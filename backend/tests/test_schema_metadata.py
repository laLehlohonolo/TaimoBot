"""Contract tests for the staged SQLAlchemy schema mapping."""
import re
import tempfile
import unittest
from pathlib import Path

from app import database
from app.schema_metadata import EXPECTED_TABLE_NAMES, metadata


def _sqlite_affinity(declared_type):
    value = (declared_type or "").upper()
    if "INT" in value:
        return "INTEGER"
    if any(token in value for token in ("CHAR", "CLOB", "TEXT")):
        return "TEXT"
    if not value or "BLOB" in value:
        return "BLOB"
    if any(token in value for token in ("REAL", "FLOA", "DOUB")):
        return "REAL"
    return "NUMERIC"


def _metadata_affinity(column):
    from sqlalchemy import Float, Integer, String, Text
    if isinstance(column.type, Integer):
        return "INTEGER"
    if isinstance(column.type, Float):
        return "REAL"
    if isinstance(column.type, (String, Text)):
        return "TEXT"
    return "NUMERIC"


def _normalize_default(value):
    if value is None:
        return None
    value = re.sub(r"\\s+", "", str(value)).upper()
    while value.startswith("(") and value.endswith(")"):
        value = value[1:-1]
    return value


class SQLAlchemySchemaMetadataTests(unittest.TestCase):
    def _initialized_database(self):
        directory = tempfile.TemporaryDirectory()
        original_path = database.DB_PATH
        database.DB_PATH = Path(directory.name) / "schema-parity.sqlite3"
        database.init_db()
        return directory, original_path, database.DB_PATH

    def _restore_database(self, directory, original_path):
        database.DB_PATH = original_path
        directory.cleanup()

    def test_metadata_contains_exact_captured_table_inventory(self):
        self.assertEqual(set(metadata.tables), EXPECTED_TABLE_NAMES)
        self.assertEqual(len(metadata.tables), 14)

    def test_metadata_columns_match_fresh_initialized_sqlite_schema(self):
        directory, original_path, _ = self._initialized_database()
        try:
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
                    self.assertEqual(actual_columns, list(table.columns.keys()),
                                     f"Column inventory differs for {table_name}")
        finally:
            self._restore_database(directory, original_path)

    def test_sqlite_type_affinities_match_metadata_for_every_column(self):
        directory, original_path, _ = self._initialized_database()
        try:
            with database.get_connection() as connection:
                for table_name, table in metadata.tables.items():
                    actual = {row["name"]: row for row in connection.execute(
                        f'PRAGMA table_info("{table_name}")')}
                    for column in table.columns:
                        self.assertEqual(
                            _sqlite_affinity(actual[column.name]["type"]),
                            _metadata_affinity(column),
                            f"Type affinity differs: {table_name}.{column.name}",
                        )
        finally:
            self._restore_database(directory, original_path)

    def test_non_primary_key_nullability_matches_metadata(self):
        directory, original_path, _ = self._initialized_database()
        try:
            with database.get_connection() as connection:
                for table_name, table in metadata.tables.items():
                    actual = {row["name"]: row for row in connection.execute(
                        f'PRAGMA table_info("{table_name}")')}
                    for column in table.columns:
                        if column.primary_key:
                            # SQLite reports notnull=0 for some rowid-backed PKs;
                            # this is not equivalent to an ordinary nullable column.
                            continue
                        self.assertEqual(
                            bool(actual[column.name]["notnull"]),
                            not column.nullable,
                            f"Nullability differs: {table_name}.{column.name}",
                        )
        finally:
            self._restore_database(directory, original_path)

    def test_server_defaults_match_for_every_column(self):
        directory, original_path, _ = self._initialized_database()
        try:
            with database.get_connection() as connection:
                for table_name, table in metadata.tables.items():
                    actual = {row["name"]: row for row in connection.execute(
                        f'PRAGMA table_info("{table_name}")')}
                    for column in table.columns:
                        expected = (
                            column.server_default.arg.text
                            if column.server_default is not None
                            and hasattr(column.server_default.arg, "text")
                            else None
                        )
                        self.assertEqual(
                            _normalize_default(actual[column.name]["dflt_value"]),
                            _normalize_default(expected),
                            f"Default differs: {table_name}.{column.name}",
                        )
        finally:
            self._restore_database(directory, original_path)

    def test_unique_constraints_match_sqlite_unique_indexes(self):
        directory, original_path, _ = self._initialized_database()
        try:
            with database.get_connection() as connection:
                for table_name, table in metadata.tables.items():
                    expected = {
                        frozenset(column.name for column in constraint.columns)
                        for constraint in table.constraints
                        if constraint.__class__.__name__ == "UniqueConstraint"
                    }
                    expected.update(
                        frozenset((column.name,))
                        for column in table.columns if column.unique
                    )
                    actual = set()
                    for index in connection.execute(f'PRAGMA index_list("{table_name}")'):
                        if index["unique"] and index["origin"] == "u":
                            names = tuple(row["name"] for row in connection.execute(
                                f'PRAGMA index_info("{index["name"]}")'))
                            actual.add(frozenset(names))
                    self.assertEqual(actual, expected, f"Unique constraints differ: {table_name}")
        finally:
            self._restore_database(directory, original_path)

    def test_named_index_columns_and_order_match_sqlite(self):
        directory, original_path, _ = self._initialized_database()
        try:
            expected = {
                index.name: (table.name, tuple(column.name for column in index.columns))
                for table in metadata.tables.values() for index in table.indexes
            }
            with database.get_connection() as connection:
                actual = {}
                for table_name in EXPECTED_TABLE_NAMES:
                    for index in connection.execute(f'PRAGMA index_list("{table_name}")'):
                        if index["origin"] == "c":
                            columns = tuple(row["name"] for row in connection.execute(
                                f'PRAGMA index_info("{index["name"]}")'))
                            actual[index["name"]] = (table_name, columns)
            self.assertEqual(actual, expected)
        finally:
            self._restore_database(directory, original_path)

    def test_email_unique_index_preserves_nocase_collation(self):
        directory, original_path, _ = self._initialized_database()
        try:
            with database.get_connection() as connection:
                indexes = connection.execute('PRAGMA index_list("users")').fetchall()
                unique_index = next(row["name"] for row in indexes
                                    if row["unique"] and row["origin"] == "u")
                details = connection.execute(
                    f'PRAGMA index_xinfo("{unique_index}")'
                ).fetchall()
                email = next(row for row in details if row["name"] == "email")
                self.assertEqual(email["coll"], "NOCASE")
                self.assertEqual(metadata.tables["users"].c.email.type.collation, "NOCASE")
        finally:
            self._restore_database(directory, original_path)

    def test_metadata_declares_all_captured_foreign_key_relationships(self):
        foreign_keys = {
            (table.name, element.parent.name, element.column.table.name,
             element.column.name, element.ondelete)
            for table in metadata.tables.values()
            for constraint in table.foreign_key_constraints
            for element in constraint.elements
        }
        self.assertEqual(len(foreign_keys), 13)
        self.assertIn(("participant_milestones", "user_id", "users", "user_id", "CASCADE"),
                      foreign_keys)
        self.assertIn(("strategy_knowledge", "owner_user_id", "users", "user_id", "CASCADE"),
                      foreign_keys)

    def test_metadata_declares_all_twelve_named_indexes(self):
        named_indexes = {index.name for table in metadata.tables.values()
                         for index in table.indexes}
        self.assertEqual(len(named_indexes), 12)
        self.assertIn("idx_trades_account", named_indexes)
        self.assertIn("idx_copy_relationships_follower", named_indexes)


if __name__ == "__main__":
    unittest.main()
