# TaimoBot Persistence Boundary Design

**Branch:** `database-portability-foundation`  
**Status:** Proposed design for review through implementation tests  
**Runtime changes:** None

## 1. Application database access map

The current persistence entry point is `backend/app/database.py:get_connection()`. The following application modules obtain connections and execute SQL directly:

- Identity/security: `auth.py`, `auth_routes.py`, `safety.py`
- Trading/accounting: `execution.py`, `copy_trading.py`, `history.py`
- Strategy: `strategy_knowledge.py`
- Operations: `main.py`, `maintenance_scheduler.py`, `maintenance.py`
- Schema and connection lifecycle: `database.py`

This means a portability change cannot be confined to the connection factory. The application currently passes raw connection objects into services and depends on driver-specific row and error behaviour in some places.

## 2. Recommended technical direction

Evaluate **SQLAlchemy Core + Alembic** as the portability foundation, while retaining the existing SQLite implementation until the replacement passes the complete regression suite.

Reasons:
- SQLAlchemy Core provides explicit connection and transaction scopes and dialect-aware SQL compilation for PostgreSQL, MySQL and SQL Server.
- Alembic provides ordered, versioned schema migrations rather than relying solely on startup-time schema introspection.
- TiDB can be evaluated through the MySQL dialect/driver path, but remains a separate compatibility target.
- SQLAlchemy does not automatically make locking, isolation, DDL, collation, numeric precision or backup/restore identical. Those remain engine-specific and must be explicit.

This is a proposed dependency direction, not a claim that it has been installed or validated in this repository.

## 3. Boundary contract

Application services should depend on a small, documented persistence contract:

1. **Connection scope:** acquire/release a connection safely; never leak open connections.
2. **Transaction scope:** begin, commit and rollback with predictable exception handling.
3. **Rows/results:** stable named-column access and predictable row counts.
4. **Integrity errors:** translate unique, foreign-key and check violations into application-level categories without leaking driver-specific exception types.
5. **Configuration:** explicitly select the backend; reject unknown values and fail closed if the configured database is unavailable. No silent fallback from PostgreSQL/MySQL/SQL Server to SQLite.
6. **Migrations:** run through a separate controlled migration command, not concurrently from every API worker at application startup.
7. **Health:** expose readiness only after database connectivity and expected schema version are verified.

Avoid a generic SQL string-rewriting layer. SQL placeholders, catalog inspection, upsert syntax, locking and DDL must use the selected dialect's supported APIs or explicit dialect-specific implementations.

## 4. Transaction invariants to encode in contract tests

| Invariant | Required test |
|---|---|
| Atomic write | A failure halfway through a multi-row operation rolls back every related change |
| Duplicate prevention | Replaying the same client order/idempotency key does not create a second trade or ledger effect |
| Concurrent account risk | Simultaneous trade requests cannot exceed the 1% combined open-risk cap |
| Trade lifecycle | Concurrent close attempts result in one effective close and one balance update |
| Copy execution | Concurrent workers cannot create duplicate follower trades for one relationship/source trade |
| Ownership | A participant cannot read or mutate another participant's account/trades |
| Foreign keys | Invalid account/user/trade references are rejected |
| Registration | Concurrent registrations with case-variant versions of the same email cannot create duplicate identities |
| Rollback | Failed registration/session creation leaves no partial identity/session state |
| Maintenance claims | Two workers cannot claim the same scheduled run or lease simultaneously |
| Schema upgrade | A migration can be safely resumed/retried according to its documented transactional guarantees |

These tests must run against each backend before that backend is declared supported.

## 5. SQLite reference-adapter requirements

SQLite remains the reference backend during the first refactor. The adapter must preserve:
- Foreign-key enforcement on every connection.
- Existing busy timeout and connection-close behaviour.
- Existing restore quiescence and file-lock protections until SQLite recovery is deliberately redesigned.
- Existing schema and migration outcomes.
- Existing test fixtures and recovery scripts.
- Existing transaction boundaries and row-count checks.

The SQLite restore subsystem is not to be generalized into a fake cross-database abstraction. Server database backup/restore must be implemented independently for each engine.

## 6. Migration command and rollout policy

Proposed operational flow:

1. Select backend using explicit configuration.
2. Validate the database connection and required capabilities.
3. Run a single controlled migration process using Alembic.
4. Verify expected schema version and constraints.
5. Run database contract tests and business-invariant tests.
6. Run a data migration rehearsal using a copy of the SQLite database.
7. Reconcile table row counts, account balances, trade counts, realized P&L, costs, copy relationships and idempotency records.
8. Only after all checks pass, consider a controlled staging cutover. Keep the original SQLite database immutable as a rollback source until the rollback window is closed.

No production cutover is authorized by this design document.

## 7. Dependency and compatibility plan

- PostgreSQL: first independent server-database implementation.
- MySQL 8.4: second independent implementation.
- SQL Server Express: separate dialect/driver and migration suite.
- TiDB: evaluate against the MySQL path with its own integration suite; do not infer support from protocol compatibility alone.
- SQLite: retained as development/reference backend.

Driver and migration dependencies should be pinned in the backend dependency manifest and tested in CI. Do not add all database drivers before the adapter and test harness are ready.

## 8. Explicit non-goals for this phase

- Running all database servers simultaneously.
- Enabling live trading or accepting real participant funds.
- Creating paid cloud resources or entering billing details.
- Changing financial calculations or historical balances as a side effect of database portability.
- Declaring any non-SQLite backend production-ready before its own release gates pass.

## 9. Next implementation task

Build a SQLite persistence contract test harness first, without changing the application runtime. Use temporary databases and test transaction commit/rollback, connection lifecycle, row access, uniqueness, foreign keys and error translation. Then refactor one low-risk service as a proof of concept and run the complete existing suite before expanding the boundary.
