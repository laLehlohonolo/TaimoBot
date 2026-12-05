# TaimoBot Alembic Migration Framework

**Branch:** `database-portability-foundation`  
**Status:** framework scaffold only; no schema revision or runtime cutover  
**Runtime:** existing SQLite application path remains authoritative

## What is introduced

- Alembic is added as a bounded dependency.
- `backend/alembic.ini` points to `backend/migrations`.
- `backend/migrations/env.py` resolves the explicitly configured `TAIMOBOT_DATABASE_URL` through the isolated SQLAlchemy engine factory.
- Migrations are a separate, manually invoked operation. FastAPI startup does not invoke Alembic.
- The environment supports online and offline migration execution once reviewed revisions exist.

## Why there is deliberately no baseline revision yet

The current schema is created and evolved through `app/database.py` startup DDL and imperative migrations. Several columns, constraints, indexes, legacy backfills, restore locks, and SQLite-specific transaction semantics must be mapped before a baseline is safe.

A generated partial baseline can be dangerous: Alembic autogeneration may interpret unmapped existing tables or columns as objects to remove. Therefore:

- `target_metadata` remains unset until the full schema mapping is reviewed.
- No migration revision is registered yet.
- CI tests that the framework loads and that no premature revision exists.
- No command in this phase changes a database.
- Do not run `alembic revision --autogenerate` against the live schema.

## Required gates before first baseline

1. Map every current table, column, primary key, unique constraint, check, foreign key, cascade and index.
2. Represent SQLite-specific features explicitly or document why a reviewed dialect-specific migration is needed.
3. Compare SQLAlchemy metadata with a freshly initialized SQLite database and a database upgraded through every legacy startup migration.
4. Test baseline stamping and upgrade on disposable copies, never on the only copy of participant data.
5. Add reversible, numbered migrations with explicit review and rollback/recovery evidence.
6. Run the complete backend suite and persistence contract suite before any runtime repository is switched.

## No portability claim

Installing Alembic does not make TaimoBot multi-database compatible. PostgreSQL, MySQL 8.4, SQL Server Express and TiDB still require independent connection, migration, concurrency, financial precision, backup/restore and business-invariant tests.
