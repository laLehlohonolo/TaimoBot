# TaimoBot Database Portability Plan

**Status:** Architecture foundation / audit in progress  
**Working branch:** `database-portability-foundation`  
**Primary production target:** PostgreSQL  
**Compatibility targets:** MySQL 8.4 LTS, Microsoft SQL Server Express, and TiDB's MySQL-compatible mode  
**Development fallback:** SQLite

## 1. Objective

Make TaimoBot's persistence layer portable without weakening trade, account, risk, authentication, copy-trading, audit, or recovery guarantees.

Database portability does not mean running four or five database servers at once. It means one application persistence contract with independently tested database implementations, selected explicitly by configuration.

No paid hosting or cloud resources are part of this work.

## 2. Current-state findings

The current backend is deeply coupled to Python's `sqlite3` API and SQLite SQL semantics. The initial repository audit found:

- `backend/app/database.py` owns SQLite connections, `sqlite3.Row`, foreign-key PRAGMAs, SQLite authorizers, file-backed connection tracking, and restore coordination using `fcntl.flock`.
- Schema creation and upgrades use `connection.executescript()`, `PRAGMA table_info`, `sqlite_master`, `INSERT OR IGNORE`, and SQLite-specific DDL.
- Application queries use qmark placeholders (`?`) and DB-API `.execute()` calls throughout authentication, account, trade, copy-trading, safety, and strategy modules.
- Critical write paths use `BEGIN IMMEDIATE` to serialize state transitions.
- Maintenance and restore code relies on SQLite database files, sidecar files, file hashing, file replacement, and SQLite-specific integrity checks.
- Some modules and tests import `sqlite3` directly, so replacing only the connection factory would not create genuine portability.

These are migration constraints, not reasons to discard the existing protections.

## 3. Target architecture

Introduce a persistence boundary with these responsibilities:

1. **Configuration:** explicit backend selection, validated at startup. No silent fallback from a configured production database to SQLite.
2. **Connection and transaction contract:** a documented application-level interface for connections, rows, transactions, commit/rollback, and integrity errors.
3. **Dialect-specific schema migrations:** versioned migrations that can be applied and verified independently on each supported engine.
4. **Repository/query boundary:** application services must not depend on a particular driver's exception classes, row objects, placeholder syntax, or database catalog.
5. **Engine-specific operations:** locking, idempotency, uniqueness, isolation, and recovery semantics must be implemented and tested per engine rather than approximated by SQL string replacement.
6. **Operational safeguards:** backup, restore, migration, health checks, and recovery procedures must match the selected engine.

An ORM or SQL toolkit may be used where it makes the boundary safer, but introducing one is not itself proof of portability. Existing business invariants and transaction boundaries remain authoritative.

## 4. Compatibility matrix and order

| Engine | Intended role | Current status |
|---|---|---|
| SQLite | Local development, existing regression suite, portable fallback | Existing implementation; preserve |
| PostgreSQL | First production target | Planned; not yet implemented |
| MySQL 8.4 LTS | Additional relational compatibility target | Planned; not yet implemented |
| SQL Server Express | Additional compatibility target | Planned; not yet implemented |
| TiDB MySQL-compatible | Evaluate against MySQL contract | Planned; not yet implemented |

TiDB is not identical to MySQL. Its documented compatibility is centered on common MySQL 5.7/8.0 syntax and protocol, with unsupported features and behavioural differences. It must pass its own integration suite before being declared supported.

## 5. Non-negotiable invariants

- Combined open risk remains capped at 1% per paper account.
- Trade opening, closing, copy replication, and account-balance changes remain atomic.
- Idempotency keys and uniqueness constraints continue to prevent duplicate orders and duplicate ledger effects.
- Account ownership and authentication isolation remain enforced in the database and application.
- Audit history is append-preserving; migrations must not silently rewrite historical financial outcomes.
- A failed migration or restore must not leave the active database partially upgraded or ambiguous.
- The paper-trading/live-trading boundary remains unchanged. No live trading is enabled by database work.
- A production configuration must fail closed if its database cannot be reached or validated.

## 6. Migration sequence

### Phase A — Complete the dependency inventory
- Enumerate every direct `sqlite3` import, SQLite-only SQL statement, transaction boundary, schema migration, and file-level recovery operation.
- Identify tests that assume SQLite connection types or file paths.
- Record current schema and migration ordering.
- Do not change runtime behaviour in this phase.

### Phase B — Define and test the persistence contract
- Define connection, row, transaction, integrity-error, migration, and health-check contracts.
- Keep the SQLite adapter as the reference implementation.
- Add contract tests for commit, rollback, uniqueness, foreign keys, concurrent writes, and idempotency.
- Preserve existing SQLite tests as regression coverage.

### Phase C — PostgreSQL implementation
- Add PostgreSQL driver and dialect-specific migrations.
- Replace SQLite-only transaction assumptions with PostgreSQL-safe transaction and locking behaviour.
- Implement backup/restore and migration verification for PostgreSQL; do not reuse SQLite file-copy recovery logic.
- Run the same persistence contract and business-invariant suites against PostgreSQL.

### Phase D — MySQL 8.4 LTS implementation
- Add MySQL-specific migrations and transaction/locking behaviour.
- Verify numeric precision, uniqueness, foreign keys, case-insensitive email handling, and idempotency.
- Run the same contract and business-invariant suites.

### Phase E — SQL Server Express implementation
- Add SQL Server-specific driver, migrations, locking behaviour, and operational recovery.
- Verify isolation, identity/primary-key behaviour, constraints, and error translation.
- Run the same contract and business-invariant suites.

### Phase F — TiDB evaluation
- Run the MySQL contract suite against a TiDB instance.
- Record any unsupported SQL, transaction, locking, or DDL behaviour.
- Mark TiDB supported only if all required invariants pass; otherwise document the exact exclusions.

## 7. Release gates

A database backend is not production-ready until all of the following are demonstrated:

- Clean database creation and upgrade from every supported prior schema version.
- Data-preserving migration with row counts and financial-ledger reconciliation.
- Atomic trade open/close and copy-trade workflows under concurrent requests.
- Duplicate request/idempotency tests.
- Authentication, ownership, and foreign-key tests.
- Risk-limit enforcement under concurrency.
- Backup, restore, rollback, and corruption-recovery drills appropriate to that engine.
- Health checks that verify database connectivity and schema readiness without exposing secrets.
- Full regression suite green on the target backend.
- Explicit configuration and documentation of backup retention, free-tier limits, and operational risks.

A green SQLite suite alone does not certify PostgreSQL, MySQL, SQL Server, or TiDB.

## 8. Cost and deployment policy

- Use local/container-based databases and free development allowances where available.
- Do not create paid resources, attach billing, or upgrade a provider plan without fresh explicit approval.
- Free tiers may throttle, pause, suspend connections, or lack backups. They are suitable for development and controlled testing, not automatically suitable for financial production records.
- Before any real participants or real funds are involved, require managed backups, tested restores, monitoring, access controls, and an affordable operational plan.

## 9. Immediate next work

Complete the dependency inventory and build the persistence contract around the existing SQLite implementation first. Do not bulk-rewrite queries or switch the live application to a new engine until the contract tests and migration plan are in place.
