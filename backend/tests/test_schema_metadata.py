"""Contract tests for the staged SQLAlchemy schema mapping."""
import re
import tempfile
import unittest
from pathlib import Path

from app import database
from app.schema_metadata import EXPECTED_TABLE_NAMES, metadata
from scripts.dump_sqlite_schema import capture_schema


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


def _normalize_sql(value):
    if value is None:
        return None
    value = re.sub(r"\s+", "", str(value)).upper()
    while value.startswith("(") and value.endswith(")"):
        value = value[1:-1]
    return value


def _extract_check_expressions(create_sql):
    """Extract CHECK expressions while respecting nested parentheses."""
    expressions = []
    upper = create_sql.upper()
    cursor = 0
    while True:
        start = upper.find("CHECK", cursor)
        if start < 0:
            break
        opening = upper.find("(", start + len("CHECK"))
        if opening < 0:
            break
        depth = 0
        quote = None
        for index in range(opening, len(create_sql)):
            char = create_sql[index]
            if quote:
                if char == quote:
                    quote = None
                continue
            if char in ("'", '"', "`"):
                quote = char
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    expressions.append(create_sql[opening + 1:index])
                    cursor = index + 1
                    break
        else:
            raise AssertionError("Unbalanced CHECK expression in SQLite schema")
    return {_normalize_sql(expression) for expression in expressions}


class SQLAlchemySchemaMetadataTests(unittest.TestCase):
    def _initialized_database(self):
        directory = tempfile.TemporaryDirectory()
        original_path = database.DB_PATH
        database.DB_PATH = Path(directory.name) / "schema-parity.sqlite3"
        database.init_db()
        return directory, original_path

    def _restore_database(self, directory, original_path):
        database.DB_PATH = original_path
        directory.cleanup()

    def test_metadata_contains_exact_captured_table_inventory(self):
        self.assertEqual(set(metadata.tables), EXPECTED_TABLE_NAMES)
        self.assertEqual(len(metadata.tables), 14)

    def test_metadata_columns_match_fresh_initialized_sqlite_schema(self):
        directory, original_path = self._initialized_database()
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

    def test_declared_sqlite_column_types_match_metadata_exactly(self):
        directory, original_path = self._initialized_database()
        try:
            from sqlalchemy import Float, Integer, String, Text

            def declared_type(column):
                if isinstance(column.type, Integer):
                    return "INTEGER"
                if isinstance(column.type, Float):
                    return "REAL"
                if isinstance(column.type, (String, Text)):
                    return "TEXT"
                self.fail(f"Unmapped SQLAlchemy type: {column.type!r}")

            with database.get_connection() as connection:
                for table_name, table in metadata.tables.items():
                    actual = {
                        row["name"]: (row["type"] or "").strip().upper()
                        for row in connection.execute(
                            f'PRAGMA table_info("{table_name}")'
                        )
                    }
                    for column in table.columns:
                        self.assertEqual(
                            actual[column.name],
                            declared_type(column),
                            f"Declared SQLite type differs: {table_name}.{column.name}",
                        )
        finally:
            self._restore_database(directory, original_path)

    def test_sqlite_type_affinities_match_metadata_for_every_column(self):
        directory, original_path = self._initialized_database()
        try:
            with database.get_connection() as connection:
                for table_name, table in metadata.tables.items():
                    actual = {row["name"]: row for row in connection.execute(
                        f'PRAGMA table_info("{table_name}")')}
                    for column in table.columns:
                        self.assertEqual(_sqlite_affinity(actual[column.name]["type"]),
                                         _metadata_affinity(column),
                                         f"Type affinity differs: {table_name}.{column.name}")
        finally:
            self._restore_database(directory, original_path)

    def test_non_primary_key_nullability_matches_metadata(self):
        directory, original_path = self._initialized_database()
        try:
            with database.get_connection() as connection:
                for table_name, table in metadata.tables.items():
                    actual = {row["name"]: row for row in connection.execute(
                        f'PRAGMA table_info("{table_name}")')}
                    for column in table.columns:
                        if column.primary_key:
                            # SQLite reports notnull=0 for some rowid-backed PKs.
                            continue
                        self.assertEqual(bool(actual[column.name]["notnull"]),
                                         not column.nullable,
                                         f"Nullability differs: {table_name}.{column.name}")
        finally:
            self._restore_database(directory, original_path)

    def test_server_defaults_match_for_every_column(self):
        directory, original_path = self._initialized_database()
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
                        self.assertEqual(_normalize_sql(actual[column.name]["dflt_value"]),
                                         _normalize_sql(expected),
                                         f"Default differs: {table_name}.{column.name}")
        finally:
            self._restore_database(directory, original_path)

    def test_unique_constraints_match_sqlite_unique_indexes(self):
        directory, original_path = self._initialized_database()
        try:
            with database.get_connection() as connection:
                for table_name, table in metadata.tables.items():
                    expected = {
                        tuple(column.name for column in constraint.columns)
                        for constraint in table.constraints
                        if constraint.__class__.__name__ == "UniqueConstraint"
                    }
                    expected.update((column.name,)
                                    for column in table.columns if column.unique)
                    actual = set()
                    for index in connection.execute(f'PRAGMA index_list("{table_name}")'):
                        if index["unique"] and index["origin"] == "u":
                            names = tuple(row["name"] for row in connection.execute(
                                f'PRAGMA index_info("{index["name"]}")'))
                            actual.add(names)
                    self.assertEqual(actual, expected,
                                     f"Unique constraints differ: {table_name}")
        finally:
            self._restore_database(directory, original_path)

    def test_named_index_columns_and_order_match_sqlite(self):
        directory, original_path = self._initialized_database()
        try:
            expected = {
                index.name: (
                    table.name,
                    tuple(column.name for column in index.columns),
                    bool(index.unique),
                    bool(index.dialect_options["sqlite"].get("where")),
                )
                for table in metadata.tables.values() for index in table.indexes
            }
            with database.get_connection() as connection:
                actual = {}
                for table_name in EXPECTED_TABLE_NAMES:
                    for index in connection.execute(f'PRAGMA index_list("{table_name}")'):
                        if index["origin"] == "c":
                            columns = tuple(row["name"] for row in connection.execute(
                                f'PRAGMA index_info("{index["name"]}")'))
                            actual[index["name"]] = (
                                table_name,
                                columns,
                                bool(index["unique"]),
                                bool(index["partial"]),
                            )
            self.assertEqual(actual, expected)
        finally:
            self._restore_database(directory, original_path)

    def test_named_index_collation_and_sort_direction_match_metadata(self):
        directory, original_path = self._initialized_database()
        try:
            expected = {}
            for table in metadata.tables.values():
                for index in table.indexes:
                    expected[index.name] = [
                        (
                            expression.name,
                            getattr(expression.type, "collation", None) or "BINARY",
                            0,
                        )
                        for expression in index.expressions
                    ]

            with database.get_connection() as connection:
                actual = {}
                for table_name in EXPECTED_TABLE_NAMES:
                    for index in connection.execute(f'PRAGMA index_list("{table_name}")'):
                        if index["origin"] != "c":
                            continue
                        key_columns = [
                            row for row in connection.execute(
                                f'PRAGMA index_xinfo("{index["name"]}")'
                            )
                            if row["key"]
                        ]
                        actual[index["name"]] = [
                            (row["name"], row["coll"], row["desc"])
                            for row in sorted(key_columns, key=lambda row: row["seqno"])
                        ]

            self.assertEqual(actual, expected,
                             "Named index columns, collations, or sort directions differ")
        finally:
            self._restore_database(directory, original_path)

    def test_unique_constraint_collations_match_metadata(self):
        directory, original_path = self._initialized_database()
        try:
            expected = {}
            for table_name, table in metadata.tables.items():
                constraints = [
                    tuple(constraint.columns)
                    for constraint in table.constraints
                    if constraint.__class__.__name__ == "UniqueConstraint"
                ]
                constraints.extend(
                    (column,)
                    for column in table.columns
                    if column.unique
                )
                expected[table_name] = {
                    tuple(column.name for column in columns): tuple(
                        getattr(column.type, "collation", None) or "BINARY"
                        for column in columns
                    )
                    for columns in constraints
                }

            with database.get_connection() as connection:
                for table_name in EXPECTED_TABLE_NAMES:
                    actual = {}
                    for index in connection.execute(
                        f'PRAGMA index_list("{table_name}")'
                    ):
                        if not index["unique"] or index["origin"] != "u":
                            continue
                        key_columns = [
                            row for row in connection.execute(
                                f'PRAGMA index_xinfo("{index["name"]}")'
                            )
                            if row["key"]
                        ]
                        key_columns.sort(key=lambda row: row["seqno"])
                        names = tuple(row["name"] for row in key_columns)
                        collations = tuple(row["coll"] for row in key_columns)
                        actual[names] = collations
                    self.assertEqual(
                        actual, expected[table_name],
                        f"Unique constraint collations differ: {table_name}",
                    )
        finally:
            self._restore_database(directory, original_path)

    def test_email_unique_index_preserves_nocase_collation(self):
        directory, original_path = self._initialized_database()
        try:
            with database.get_connection() as connection:
                indexes = connection.execute('PRAGMA index_list("users")').fetchall()
                unique_index = next(row["name"] for row in indexes
                                    if row["unique"] and row["origin"] == "u")
                details = connection.execute(f'PRAGMA index_xinfo("{unique_index}")').fetchall()
                email = next(row for row in details if row["name"] == "email")
                self.assertEqual(email["coll"], "NOCASE")
                self.assertEqual(metadata.tables["users"].c.email.type.collation, "NOCASE")
        finally:
            self._restore_database(directory, original_path)

    def test_foreign_key_columns_and_delete_actions_match_sqlite(self):
        directory, original_path = self._initialized_database()
        try:
            expected = {
                (table.name, element.parent.name, element.column.table.name,
                 element.column.name, (element.ondelete or "NO ACTION").upper(),
                 (element.onupdate or "NO ACTION").upper())
                for table in metadata.tables.values()
                for constraint in table.foreign_key_constraints
                for element in constraint.elements
            }
            with database.get_connection() as connection:
                actual = set()
                for table_name in EXPECTED_TABLE_NAMES:
                    for row in connection.execute(f'PRAGMA foreign_key_list("{table_name}")'):
                        actual.add((table_name, row["from"], row["table"], row["to"],
                                    row["on_delete"].upper(),
                                    row["on_update"].upper()))
            self.assertEqual(actual, expected)
        finally:
            self._restore_database(directory, original_path)

    def test_check_constraints_match_sqlite_create_table_definitions(self):
        directory, original_path = self._initialized_database()
        try:
            expected = {
                table_name: {
                    _normalize_sql(constraint.sqltext)
                    for constraint in table.constraints
                    if constraint.__class__.__name__ == "CheckConstraint"
                }
                for table_name, table in metadata.tables.items()
            }
            with database.get_connection() as connection:
                for table_name in EXPECTED_TABLE_NAMES:
                    row = connection.execute(
                        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                        (table_name,),
                    ).fetchone()
                    actual = _extract_check_expressions(row["sql"])
                    self.assertEqual(actual, expected[table_name],
                                     f"CHECK constraints differ: {table_name}")
        finally:
            self._restore_database(directory, original_path)

    def test_append_only_trigger_inventory_matches_portability_contract(self):
        directory, original_path = self._initialized_database()
        expected = {
            "trg_brain_calendar_record_immutable": (
                "brain_session_calendars",
                "BEFOREUPDATEOFRECORD_JSONONBRAIN_SESSION_CALENDARS",
            ),
            "trg_brain_calendar_no_delete": (
                "brain_session_calendars",
                "BEFOREDELETEONBRAIN_SESSION_CALENDARS",
            ),
            "trg_brain_session_calendar_decisions_no_update": (
                "brain_session_calendar_decisions",
                "BEFOREUPDATEONBRAIN_SESSION_CALENDAR_DECISIONS",
            ),
            "trg_brain_session_calendar_decisions_no_delete": (
                "brain_session_calendar_decisions",
                "BEFOREDELETEONBRAIN_SESSION_CALENDAR_DECISIONS",
            ),
            "trg_brain_session_calendar_audit_no_update": (
                "brain_session_calendar_audit",
                "BEFOREUPDATEONBRAIN_SESSION_CALENDAR_AUDIT",
            ),
            "trg_brain_session_calendar_audit_no_delete": (
                "brain_session_calendar_audit",
                "BEFOREDELETEONBRAIN_SESSION_CALENDAR_AUDIT",
            ),
        }
        try:
            with database.get_connection() as connection:
                rows = connection.execute(
                    "SELECT name, tbl_name, sql FROM sqlite_master "
                    "WHERE type = 'trigger'"
                ).fetchall()
                actual = {row["name"]: row for row in rows}
                self.assertEqual(set(actual), set(expected))
                for trigger_name, (table_name, event_signature) in expected.items():
                    self.assertEqual(actual[trigger_name]["tbl_name"], table_name)
                    normalized_sql = _normalize_sql(actual[trigger_name]["sql"])
                    self.assertIn(
                        event_signature,
                        normalized_sql,
                        f"Trigger event differs: {trigger_name}",
                    )
        finally:
            self._restore_database(directory, original_path)

    def test_primary_key_columns_and_order_match_sqlite(self):
        directory, original_path = self._initialized_database()
        try:
            with database.get_connection() as connection:
                for table_name, table in metadata.tables.items():
                    expected = [
                        column.name for column in table.primary_key.columns
                    ]
                    actual_rows = connection.execute(
                        f'PRAGMA table_info("{table_name}")'
                    ).fetchall()
                    actual = [
                        row["name"] for row in sorted(
                            (row for row in actual_rows if row["pk"]),
                            key=lambda row: row["pk"],
                        )
                    ]
                    self.assertEqual(
                        actual, expected,
                        f"Primary-key columns or ordinal differ: {table_name}",
                    )
                    self.assertEqual(
                        len(actual), len(expected),
                        f"Primary-key cardinality differs: {table_name}",
                    )
        finally:
            self._restore_database(directory, original_path)

    def test_sqlite_integer_primary_key_rowid_alias_matches_metadata(self):
        from sqlalchemy import Integer

        directory, original_path = self._initialized_database()
        try:
            with database.get_connection() as connection:
                for table_name, table in metadata.tables.items():
                    primary_key_columns = list(table.primary_key.columns)
                    expected_rowid_alias = (
                        len(primary_key_columns) == 1
                        and isinstance(primary_key_columns[0].type, Integer)
                        and not isinstance(primary_key_columns[0].type, type(None))
                    )
                    actual_rows = connection.execute(
                        f'PRAGMA table_info("{table_name}")'
                    ).fetchall()
                    actual_primary_keys = [
                        row for row in actual_rows if row["pk"]
                    ]
                    actual_rowid_alias = (
                        len(actual_primary_keys) == 1
                        and actual_primary_keys[0]["type"].strip().upper() == "INTEGER"
                    )
                    self.assertEqual(
                        actual_rowid_alias, expected_rowid_alias,
                        f"SQLite INTEGER PRIMARY KEY rowid-alias semantics differ: {table_name}",
                    )
        finally:
            self._restore_database(directory, original_path)

    def test_schema_audit_preserves_index_details_and_trigger_definitions(self):
        directory, original_path = self._initialized_database()
        try:
            with database.get_connection() as connection:
                snapshot = capture_schema(connection)

            # The audit must retain executable source SQL, not just object names.
            objects = {
                (item["type"], item["name"]): item
                for item in snapshot["objects"]
            }
            trigger_names = {
                "trg_brain_calendar_record_immutable",
                "trg_brain_calendar_no_delete",
                "trg_brain_session_calendar_decisions_no_update",
                "trg_brain_session_calendar_decisions_no_delete",
                "trg_brain_session_calendar_audit_no_update",
                "trg_brain_session_calendar_audit_no_delete",
            }
            for trigger_name in trigger_names:
                trigger = objects[("trigger", trigger_name)]
                self.assertIn("RAISE(ABORT", trigger["sql"].upper())

            # index_xinfo must retain key-column order, collation and direction.
            named_index_count = 0
            for table_name, table_snapshot in snapshot["tables"].items():
                for index in table_snapshot["indexes"]:
                    if index["origin"] != "c":
                        continue
                    named_index_count += 1
                    key_columns = [
                        column for column in index["columns"] if column["key"]
                    ]
                    self.assertTrue(key_columns, f"Missing index key details: {index['name']}")
                    self.assertEqual(
                        [column["seqno"] for column in key_columns],
                        list(range(len(key_columns))),
                        f"Index key order is not explicit: {index['name']}",
                    )
                    for column in key_columns:
                        self.assertIn(column["coll"], {"BINARY", "NOCASE", "RTRIM"})
                        self.assertIn(column["desc"], {0, 1})
                    self.assertIn(("index", index["name"]), objects)

            self.assertEqual(named_index_count, 12)
            # Table CREATE statements preserve CHECK and other table-level clauses.
            for table_name in EXPECTED_TABLE_NAMES:
                self.assertIn(("table", table_name), objects)
                self.assertTrue(objects[("table", table_name)]["sql"])
        finally:
            self._restore_database(directory, original_path)

    def test_metadata_declares_all_twelve_named_indexes(self):
        named_indexes = {index.name for table in metadata.tables.values()
                         for index in table.indexes}
        self.assertEqual(len(named_indexes), 12)
        self.assertIn("idx_trades_account", named_indexes)
        self.assertIn("idx_copy_relationships_follower", named_indexes)


    def test_schema_metadata_compiles_for_postgresql_and_mysql(self):
        """Catch basic DDL portability regressions without claiming live DB support."""
        from sqlalchemy.schema import CreateIndex, CreateTable
        from sqlalchemy.dialects import mysql, postgresql

        dialects = {
            "postgresql": postgresql.dialect(),
            "mysql": mysql.dialect(),
        }
        for dialect_name, dialect in dialects.items():
            with self.subTest(dialect=dialect_name):
                compiled_tables = {}
                for table_name, table in metadata.tables.items():
                    statement = str(CreateTable(table).compile(dialect=dialect))
                    self.assertTrue(statement.strip(), table_name)
                    self.assertIn(table_name, statement)
                    compiled_tables[table_name] = statement

                compiled_indexes = []
                for table in metadata.tables.values():
                    for index in table.indexes:
                        statement = str(CreateIndex(index).compile(dialect=dialect))
                        self.assertTrue(statement.strip(), index.name)
                        self.assertIn(index.name, statement)
                        compiled_indexes.append(statement)

                self.assertEqual(set(compiled_tables), set(EXPECTED_TABLE_NAMES))
                self.assertEqual(len(compiled_indexes), 12)


if __name__ == "__main__":
    unittest.main()
