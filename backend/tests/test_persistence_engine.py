"""Contract checks for the isolated SQLAlchemy engine foundation."""
import unittest
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.persistence_engine import create_database_engine, resolve_database_url


class PersistenceEngineTests(unittest.TestCase):
    def test_database_url_is_read_from_environment(self):
        with patch.dict(
            "os.environ",
            {"TAIMOBOT_DATABASE_URL": "sqlite+pysqlite:///:memory:"},
            clear=False,
        ):
            url = resolve_database_url()

        self.assertEqual(url.get_backend_name(), "sqlite")
        self.assertEqual(url.get_driver_name(), "pysqlite")

    def test_missing_database_url_fails_clearly(self):
        with self.assertRaisesRegex(ValueError, "TAIMOBOT_DATABASE_URL"):
            resolve_database_url(environ={})

    def test_sqlite_engine_enforces_foreign_keys(self):
        engine = create_database_engine("sqlite+pysqlite:///:memory:")
        try:
            with engine.begin() as connection:
                connection.execute(text(
                    "CREATE TABLE parent (id INTEGER PRIMARY KEY)"
                ))
                connection.execute(text(
                    "CREATE TABLE child (id INTEGER PRIMARY KEY, "
                    "parent_id INTEGER NOT NULL REFERENCES parent(id))"
                ))

            with self.assertRaises(IntegrityError):
                with engine.begin() as connection:
                    connection.execute(text(
                        "INSERT INTO child (id, parent_id) VALUES (1, 999)"
                    ))
        finally:
            engine.dispose()

    def test_engine_transaction_rolls_back_on_error(self):
        engine = create_database_engine("sqlite+pysqlite:///:memory:")
        try:
            with engine.begin() as connection:
                connection.execute(text(
                    "CREATE TABLE ledger (entry_id INTEGER PRIMARY KEY, "
                    "amount INTEGER NOT NULL)"
                ))

            with self.assertRaisesRegex(RuntimeError, "rollback check"):
                with engine.begin() as connection:
                    connection.execute(text(
                        "INSERT INTO ledger (entry_id, amount) VALUES (1, 500)"
                    ))
                    raise RuntimeError("rollback check")

            with engine.connect() as connection:
                count = connection.execute(
                    text("SELECT COUNT(*) FROM ledger")
                ).scalar_one()

            self.assertEqual(count, 0)
        finally:
            engine.dispose()

    def test_common_database_urls_parse_to_expected_backends(self):
        examples = {
            "postgresql+psycopg://user:pass@localhost/taimobot": "postgresql",
            "mysql+pymysql://user:pass@localhost/taimobot": "mysql",
            "mssql+pyodbc://user:pass@localhost/taimobot": "mssql",
            "sqlite+pysqlite:///taimobot.db": "sqlite",
        }
        for raw_url, expected_backend in examples.items():
            with self.subTest(backend=expected_backend):
                self.assertEqual(
                    resolve_database_url(raw_url).get_backend_name(),
                    expected_backend,
                )


    def test_sqlite_metadata_enforces_case_insensitive_email_uniqueness(self):
        from sqlalchemy import insert
        from app.schema_metadata import metadata, users

        engine = create_database_engine("sqlite+pysqlite:///:memory:")
        try:
            metadata.create_all(engine)
            with engine.begin() as connection:
                connection.execute(insert(users).values(
                    user_id="user-one",
                    email="Trader@example.com",
                    password_hash="hash-one",
                ))

            with self.assertRaises(IntegrityError):
                with engine.begin() as connection:
                    connection.execute(insert(users).values(
                        user_id="user-two",
                        email="trader@EXAMPLE.com",
                        password_hash="hash-two",
                    ))
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
