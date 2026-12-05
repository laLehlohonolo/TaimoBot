"""Safety checks for the staged Alembic framework."""
import unittest
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


BACKEND_DIR = Path(__file__).resolve().parents[1]


class MigrationFrameworkTests(unittest.TestCase):
    def test_alembic_configuration_loads_expected_script_directory(self):
        config = Config(str(BACKEND_DIR / "alembic.ini"))
        scripts = ScriptDirectory.from_config(config)

        self.assertEqual(scripts.dir, str(BACKEND_DIR / "migrations"))
        self.assertTrue((BACKEND_DIR / "migrations" / "env.py").is_file())

    def test_no_partial_baseline_revision_is_registered_yet(self):
        config = Config(str(BACKEND_DIR / "alembic.ini"))
        scripts = ScriptDirectory.from_config(config)

        # The existing SQLite schema and startup migrations are not fully
        # represented as SQLAlchemy metadata yet. A partial baseline would
        # make autogeneration unsafe, so no revision is allowed at this stage.
        self.assertEqual(scripts.get_heads(), [])

    def test_migration_environment_does_not_run_from_application_startup(self):
        env_source = (
            BACKEND_DIR / "migrations" / "env.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("app.main", env_source)
        self.assertNotIn("init_db(", env_source)
        self.assertIn("create_database_engine", env_source)


if __name__ == "__main__":
    unittest.main()
