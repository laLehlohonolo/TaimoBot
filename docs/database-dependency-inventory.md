# TaimoBot Database Dependency Inventory

**Branch:** `database-portability-foundation`  
**Status:** Initial source-level inventory; not a completed migration audit  
**Runtime changes:** None

## 1. Confirmed application dependencies

| Area | Files | SQLite coupling observed | Migration implication |
|---|---|---|---|
| Connection and schema | `backend/app/database.py` | `sqlite3.Connection`, `sqlite3.Row`, connection authorizer, PRAGMAs, `sqlite_master`, SQLite DDL/migrations, `fcntl.flock`, file-based restore guard | Requires an explicit connection/transaction adapter and engine-specific migration/locking design |
| API and maintenance operations | `backend/app/main.py` | Imports `sqlite3`; queries `sqlite_master`; uses qmark parameters and database-specific error assumptions | Replace catalog inspection and driver-specific errors behind a persistence boundary |
| Trade execution | `backend/app/execution.py` | Uses `BEGIN IMMEDIATE` for serialized state changes | Preserve atomicity and concurrency guarantees with PostgreSQL row/transaction locking; test race conditions |
| Authentication | `backend/app/auth.py` | Imports `sqlite3`; catches `sqlite3.IntegrityError` | Translate unique/constraint violations to application-level errors |
| Maintenance scheduler | `backend/app/maintenance_scheduler.py` | Imports `sqlite3`; PRAGMA schema inspection, `BEGIN IMMEDIATE`, `sqlite_master`, driver-specific integrity errors | Separate scheduler persistence from SQLite catalog and locking semantics |
| Backup, restore and recovery | `backend/app/maintenance.py` | SQLite online backup API, PRAGMAs, `sqlite_master`, SQLite file names/sidecars, `fcntl.flock`, direct `sqlite3.Error` handling | Must be an engine-specific operational subsystem; SQLite file-copy/restore procedures cannot be reused for server databases |

## 2. Test and tooling dependencies surfaced by repository search

The initial repository search also surfaced these SQLite-aware tests and scripts:

- Tests: `backend/tests/test_auth.py`, `test_paper_trading.py`, `test_copy_trading.py`, `test_copy_closing.py`, `test_copy_replication.py`, `test_position_groups.py`, `test_cost_ledger_migration.py`, `test_maintenance_scheduler.py`, `test_session_calendar_registry_api.py`.
- Recovery/verification scripts: `backend/scripts/run_sqlite_corruption_recovery.py`, `run_recovery_inventory_hash_to_sqlite_open_races.py`, `run_restore_lock_release_retry.py`, `run_restore_process_death_recovery.py`, `run_restore_marker_crash_boundaries.py`, `run_restore_audit_append_crash_boundaries.py`, `run_recovery_inventory_api_real_artifacts.py`.
- Documentation/workflow: `docs/restore-execution-design.md`, `.github/workflows/tests.yml`.

This list comes from repository code-search results and is a starting inventory, not proof that every dependency has been found. Each test and script must be inspected before implementation.

## 3. Confirmed transaction and recovery constraints

1. Trade execution uses `BEGIN IMMEDIATE`; a target adapter must preserve the intended serialization and must be tested under concurrent opens/closes and duplicate requests.
2. Maintenance scheduler state changes also use explicit immediate transactions and driver-specific integrity exceptions.
3. Restore quiescence is implemented with process-shared file locks and a SQLite connection authorizer. A server database requires a different coordination protocol.
4. Backup creation uses SQLite's online backup API and verifies SQLite integrity/foreign keys. PostgreSQL, MySQL, SQL Server and TiDB each need their own backup, restore and verification procedure.
5. Existing migration helpers inspect SQLite schema metadata and alter tables incrementally. They must be translated into versioned, dialect-aware migrations without losing historical account/trade data.

## 4. Required next audit passes

- Search every backend module for direct `sqlite3` imports, `PRAGMA`, `sqlite_master`, qmark SQL, `INSERT OR IGNORE`, `executescript`, and `BEGIN IMMEDIATE`.
- Inspect schema creation and every migration in order; record table definitions, indexes, constraints, foreign keys, numeric precision and defaults.
- Identify direct database calls in all tests and scripts, then separate engine-specific tests from business-invariant tests.
- Map every transaction boundary for trade opening/closing, copy replication, account balance updates, idempotency, authentication and maintenance.
- Only after the inventory is reviewed, define the adapter contract and contract tests. Keep runtime behaviour unchanged until those tests pass on SQLite.

## 5. Safety and scope

- No production database switch has been made.
- No database provider, paid resource, secret, or billing method has been configured.
- SQLite remains the active implementation.
- Paper trading remains the only trading mode.
- The combined open-risk cap remains 1% per paper account.
- PostgreSQL remains the first planned migration target; MySQL 8.4, SQL Server Express and TiDB remain compatibility evaluations, not currently supported backends.
