"""Alembic environment for controlled, explicit schema migrations.

This framework is intentionally not invoked by FastAPI startup. No baseline
revision is supplied until the complete existing schema has been mapped and
reviewed; creating a partial baseline would risk destructive autogeneration.
"""
from alembic import context

from app.persistence_engine import create_database_engine, resolve_database_url

config = context.config
target_metadata = None


def run_migrations_offline():
    url = resolve_database_url()
    context.configure(
        url=url.render_as_string(hide_password=False),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    engine = create_database_engine()
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
