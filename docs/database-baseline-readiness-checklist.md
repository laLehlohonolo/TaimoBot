# Database Baseline Readiness Checklist

**Status:** Inventory and contract tests are in progress; no production baseline is authorized.
**Working branch:** `database-portability-foundation`

## Why a baseline is not being generated yet

The SQLAlchemy Core metadata is a portability mapping, not the application's migration source of truth. It is deliberately excluded from FastAPI startup. Generating an Alembic baseline now would risk treating an incomplete mapping as the complete database and could create destructive or misleading migrations.

The current SQLite reference schema contains 14 tables, 107 columns, 12 named indexes, 13 foreign-key relationships and six append-only triggers. The metadata tests compare the mapped structures with a freshly initialized SQLite database. The trigger definitions and seed data require separate handling.

## Readiness gates

A baseline may be considered only after every gate below is evidenced and reviewed.

### 1. Schema inventory
- [ ] Capture a fresh initialized SQLite schema from a disposable database.
- [ ] Reconcile every table and column, including type, nullability, default and primary-key order.
- [ ] Reconcile unique constraints, CHECK constraints, foreign keys and ON DELETE actions.
- [ ] Reconcile every named index, including column order and collation.
- [ ] Reconcile all six append-only triggers and their protected operations.
- [ ] Record SQLite-specific semantics that need deliberate translation (for example, NOCASE collation and INTEGER PRIMARY KEY rowid alias behaviour).

### 2. Data and seed contract
- [ ] Identify every startup seed and its stable key.
- [ ] Prove seed creation is idempotent.
- [ ] Prove reinitialization does not overwrite operator-managed state.
- [ ] Define how the emergency-stop singleton is created, preserved and repaired.
- [ ] Define how built-in strategy references are seeded without marking them validated.
- [ ] Define preservation rules for existing users, sessions, accounts, trades, copy records and audit history.

### 3. Migration design
- [ ] Select one target database engine and pin its supported server version.
- [ ] Write an explicit initial revision; do not rely on an unreviewed autogenerate result.
- [ ] Include indexes, constraints, triggers, collations and seed strategy explicitly.
- [ ] Define upgrade and downgrade behaviour for every object.
- [ ] Ensure downgrade does not delete or rewrite participant or audit data.
- [ ] Test migration from an empty database and from a representative existing SQLite dataset.
- [ ] Test upgrade, downgrade and re-upgrade on a disposable instance.

### 4. Runtime and operational proof
- [ ] Verify the application actually uses the selected engine and connection settings.
- [ ] Test transactions, concurrent writes, uniqueness races and foreign-key enforcement.
- [ ] Test authentication/session persistence across process restarts.
- [ ] Test paper ledger and position-group consistency under failure and rollback.
- [ ] Test backup, restore and recovery against a disposable copy.
- [ ] Run the complete backend regression suite against the target engine.
- [ ] Document any engine-specific limitations; do not claim compatibility from protocol similarity.

## Current verified evidence

- SQLAlchemy metadata is mapped for the captured 14-table SQLite schema.
- Automated tests compare the mapped table/column inventory, types, defaults, nullability, keys, indexes, CHECK constraints and foreign-key actions.
- The exact six-trigger inventory is asserted by a dedicated test.
- Separate integration tests attempt prohibited append-only writes and expect database rejection.
- Startup seed behaviour for emergency-stop state and built-in strategy references has dedicated tests.

## Explicit non-goals at this stage

- No live database is altered.
- No Alembic baseline is generated or applied.
- No PostgreSQL, MySQL, SQL Server or TiDB support is claimed.
- No paid database or hosting resource is provisioned.
- SQLite remains the runtime database until a selected engine passes all gates above.

## Decision rule

A green unit-test run is necessary but not sufficient. Baseline readiness requires completed evidence for all gates, a reviewed migration plan, and an explicit approval before any migration is applied to a persistent environment.
