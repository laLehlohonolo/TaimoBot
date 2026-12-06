"""Print a deterministic, post-init SQLite schema inventory from a disposable database.

This is an audit aid only: it never opens or modifies the configured application DB.
"""
import json
import sys
import tempfile
from pathlib import Path

# When invoked as a script, Python places this file's directory on sys.path.
# Add the backend root so the existing app package resolves consistently in CI.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import database


def capture_schema(connection):
    objects = connection.execute(
        """
        SELECT type, name, tbl_name, sql
        FROM sqlite_master
        WHERE name NOT LIKE 'sqlite_%'
        ORDER BY type, name
        """
    ).fetchall()

    tables = {}
    for row in connection.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall():
        table = row["name"]
        tables[table] = {
            "columns": [dict(item) for item in connection.execute(
                f'PRAGMA table_xinfo("{table}")'
            ).fetchall()],
            "foreign_keys": [dict(item) for item in connection.execute(
                f'PRAGMA foreign_key_list("{table}")'
            ).fetchall()],
            "indexes": [],
        }
        for index in connection.execute(
            f'PRAGMA index_list("{table}")'
        ).fetchall():
            item = dict(index)
            item["columns"] = [dict(column) for column in connection.execute(
                f'PRAGMA index_xinfo("{item["name"]}")'
            ).fetchall()]
            tables[table]["indexes"].append(item)

    return {
        "schema_version": connection.execute("PRAGMA user_version").fetchone()[0],
        "objects": [dict(row) for row in objects],
        "tables": tables,
    }


def main():
    original_path = database.DB_PATH
    try:
        with tempfile.TemporaryDirectory(prefix="taimobot-schema-audit-") as directory:
            database.DB_PATH = Path(directory) / "schema-audit.sqlite3"
            database.init_db()
            with database.get_connection() as connection:
                snapshot = capture_schema(connection)
            print(json.dumps(snapshot, indent=2, sort_keys=True))
    finally:
        database.DB_PATH = original_path


if __name__ == "__main__":
    main()
