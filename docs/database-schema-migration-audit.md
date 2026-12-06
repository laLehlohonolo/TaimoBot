# TaimoBot Relational Schema and Migration Audit

**Branch:** `database-portability-foundation`  
**Status:** First schema pass from `backend/app/database.py`; not yet an exhaustive query audit  
**Runtime changes:** None

## 1. Current schema inventory

The current initialization script creates or ensures the following tables:

| Table | Purpose | Key relationships / constraints |
|---|---|---|
| `users` | Participant identity and password hash | `user_id` primary key; email unique and case-insensitive |
| `participant_milestones` | Join date and first successful trade date | One row per user; cascades on user deletion |
| `auth_login_attempts` | Login rate-limit state keyed by email | Email primary key |
| `auth_sessions` | Hashed session tokens and expiry | Token hash primary key; user foreign key; cascades on user deletion |
| `paper_accounts` | Paper account balances and risk profile | Account primary key; optional owner foreign key; positive starting balance and non-negative balance checks |
| `trades` | Order/trade lifecycle, exposure and realized P&L | Trade primary key; unique client order ID; account foreign key; side/status/quantity/price/risk checks |
| `position_groups` | Grouped positions by account, symbol and side | Group primary key; account foreign key; side/status checks |
| `copy_relationships` | Source-to-follower account relationships | Relationship primary key; unique source/follower pair; no self-copy; both account foreign keys |
| `copy_executions` | Idempotent copy-trade execution lifecycle | Unique relationship/source-trade pair; relationship and source/copied trade foreign keys; status check |
| `system_safety_state` | Singleton emergency-stop state | Singleton ID constrained to 1; boolean-like integer constrained to 0/1 |
| `strategy_knowledge` | Strategy descriptions, provenance and evidence status | Strategy primary key; optional owner foreign key; evidence-status check |

## 2. Schema evolution currently embedded in application startup

After the initial `CREATE TABLE IF NOT EXISTS` script, `init_db()` runs helper migrations:

- `migrate_trade_columns`: adds `position_group_id`, `copied_from_trade_id`, and `copy_group_id` to `trades`.
- `migrate_trade_cost_ledger`: adds `gross_realized_pnl`, `spread_cost`, `commission_cost`, `swap_cost`, and `other_costs`; backfills gross P&L for closed legacy trades from the existing `realized_pnl` value without changing historical balances.
- `migrate_account_ownership`: adds nullable `paper_accounts.owner_user_id` referencing users.
- `migrate_participant_milestones`: creates missing milestone rows and backfills first successful trade timestamps where ownership and trade history allow it.
- `migrate_account_risk_profiles`: adds and backfills risk profile values based on starting balance thresholds.
- `migrate_copy_execution_leases`: adds lease token/expiry columns and expires legacy pending rows without a lease owner.
- Startup creates indexes for trade position/copy groups and account position groups.
- Built-in strategy knowledge is seeded with `INSERT OR IGNORE` semantics.

These are imperative, introspection-driven migrations, not a versioned migration history. Their exact ordering and idempotence must be preserved or deliberately superseded by explicit versioned migrations.

## 3. Indexes present in the inspected schema

- `idx_auth_sessions_user`
- `idx_copy_relationships_source`
- `idx_copy_relationships_follower`
- `idx_copy_executions_source_trade`
- `idx_copy_executions_copied_trade`
- `idx_trades_account`
- `idx_trades_status`
- `idx_strategy_knowledge_owner`
- `idx_strategy_knowledge_category`
- `idx_trades_position_group`
- `idx_trades_copy_group`
- `idx_position_groups_account`

The audit must still compare these against all query predicates and uniqueness requirements before designing target indexes.

## 4. Portability and financial-data risks

### 4.1 Floating-point financial values

The schema currently uses SQLite `REAL` for balances, trade quantity, entry/stop/target prices, risk amount, realized P&L and cost fields. A server-database migration must not silently change rounding or historical totals. We need to define currency precision, instrument price precision, quantity precision, rounding mode and reconciliation tolerances before choosing PostgreSQL `NUMERIC`, MySQL `DECIMAL`, or SQL Server `DECIMAL` representations.

A conversion to fixed precision is a data migration requiring before/after reconciliation and tests. It must not be mixed casually into the initial portability refactor.

### 4.2 Text timestamps

The inspected schema stores timestamps as text, often using `CURRENT_TIMESTAMP`. We need to document whether values are UTC, their exact format, and how SAST display/scheduling is applied. Target database timestamp types and default expressions must preserve one consistent instant and avoid timezone drift.

### 4.3 Case-insensitive email uniqueness

SQLite uses `COLLATE NOCASE` on the unique email field. PostgreSQL, MySQL and SQL Server have different collation and case-folding behaviours. The migration must define a consistent normalized-email policy and enforce uniqueness under concurrent registration attempts.

### 4.4 Constraints and transaction semantics

Check constraints, foreign keys, uniqueness, cascade behaviour and singleton safety state are business protections, not implementation details. They must be recreated and tested on each engine. The SQLite `BEGIN IMMEDIATE` write-serialization pattern has no safe one-line cross-database equivalent.

### 4.5 Startup migration safety

Application startup currently executes schema creation, backfills and seeds. Production migration work should be explicit, ordered, observable and fail closed. Multiple application workers must not race to run schema migrations. A failed migration must leave the prior usable schema intact or provide a verified recovery path.

## 5. Migration design requirements

Before implementing a second engine:

1. Create a numbered schema baseline and ordered migration history from the current SQLite schema.
2. Add a schema-version table and migration runner with a single-writer migration lock per engine.
3. Define a database-neutral row/connection/transaction/error contract.
4. Keep dialect-specific SQL and metadata inspection in separate migration/adapter modules.
5. Preserve every existing primary key, unique constraint, check, foreign key, cascade, and index unless a documented reviewed change is approved.
6. Define explicit money/price/quantity precision and timestamp semantics before conversion.
7. Build data export/import with row counts, foreign-key checks, uniqueness checks, and financial ledger reconciliation.
8. Test concurrent registration, trade open/close, copy execution, account balance updates, idempotency and the 1% combined-open-risk limit on the target engine.
9. Implement engine-specific backup, restore, point-in-time recovery and verification; do not reuse SQLite file recovery for server databases.

## 6. Current conclusion

The current schema is small enough to map deliberately, but the surrounding operational behaviour is not a simple database swap. The safest next implementation step is to formalize the existing SQLite behaviour as a tested persistence contract and introduce versioned migrations without changing runtime behaviour. PostgreSQL should then be implemented as the first independent adapter and migration target.

No application database was switched, no data was migrated, no paid provider was configured, and no new database backend is currently supported.


## 7. Follow-up schema inventory correction (2026-12-06)

A complete second pass over the current `backend/app/database.py` found that the first inventory above is incomplete. The current initializer contains **14 tables**, not 11. The earlier table count must not be used as a baseline for SQLAlchemy metadata or an Alembic revision.

Additional tables omitted from the first pass:

| Table | Purpose / observed structure |
|---|---|
| `brain_session_calendars` | Versioned provider/symbol calendar records; unique provider/symbol/version; source/admin review flags; immutable source record enforced by trigger |
| `brain_session_calendar_decisions` | Append-only verification/approval/rejection decisions with actor, rationale and evidence URL |
| `brain_session_calendar_audit` | Append-only calendar audit events |

The current initializer also creates **four append-only/immutability trigger protections**:
- `trg_brain_calendar_record_immutable`
- `trg_brain_calendar_no_delete`
- `trg_brain_session_calendar_decisions_no_update`
- `trg_brain_session_calendar_decisions_no_delete`
- `trg_brain_session_calendar_audit_no_update`
- `trg_brain_session_calendar_audit_no_delete`

Correction: this is six trigger objects, not four. Their exact DDL and error semantics must be preserved in any target-engine implementation. The calendar tables also include foreign keys from decisions/audit to calendar records; the current DDL does not declare cascade deletion.

The current initializer creates 12 named indexes:
- `idx_auth_sessions_user`
- `idx_copy_relationships_source`
- `idx_copy_relationships_follower`
- `idx_copy_executions_source_trade`
- `idx_copy_executions_copied_trade`
- `idx_trades_account`
- `idx_trades_status`
- `idx_strategy_knowledge_owner`
- `idx_strategy_knowledge_category`
- `idx_trades_position_group`
- `idx_trades_copy_group`
- `idx_position_groups_account`

Schema changes also include imperative additions to `trades`, `paper_accounts`, and `copy_executions`; those columns are not all visible in the original CREATE TABLE statements. A correct baseline must describe the **post-init_db() schema**, not merely the initial CREATE TABLE statements.

### Revised baseline gate

Before metadata or Alembic baseline creation, the next audit must:
1. Capture the post-initialization column definitions for all 14 tables from a fresh disposable SQLite database.
2. Capture all primary keys, unique constraints, check constraints, foreign keys, indexes, and six trigger definitions.
3. Compare that result with a separately initialized legacy-schema fixture that runs the imperative migrations.
4. Record all default expressions, nullability, affinity/type and collation behaviour.
5. Add automated parity assertions so future changes cannot silently omit a table, index, constraint or trigger.

No Alembic baseline is authorized by this inventory correction. Runtime remains on the existing SQLite path.
