# Legacy SQLite Startup Migration Inventory

**Status:** Inventory of the current startup migration path; not an Alembic revision.
**Runtime:** SQLite remains authoritative.
**Working branch:** `database-portability-foundation`

## Purpose

Before replacing the current `init_db()` migration path with versioned Alembic revisions, every existing schema and data transformation must be accounted for. These operations are not merely DDL: several backfill or classify existing records. A baseline must preserve their outcomes and must not replay them in a way that changes user data.

## Current startup operations

The application first creates missing tables and indexes with `CREATE TABLE/INDEX IF NOT EXISTS`, seeds the safety singleton and built-in strategy references, creates the Brain session-calendar tables and six append-only triggers, and then runs the following migration functions.

| Operation | Schema change | Existing-data effect | Portability concern |
|---|---|---|---|
| `migrate_trade_columns` | Adds `position_group_id`, `copied_from_trade_id`, `copy_group_id` when absent | No row values are rewritten | Conditional DDL and existing column detection |
| `migrate_trade_cost_ledger` | Adds `gross_realized_pnl`, `spread_cost`, `commission_cost`, `swap_cost`, `other_costs` when absent | For CLOSED trades with null gross P&L, copies `realized_pnl` into `gross_realized_pnl`; cost fields default to zero | Must preserve historical net P&L; no invented historical costs |
| `migrate_account_ownership` | Adds nullable `owner_user_id` foreign key when absent | Does not assign legacy accounts to a user | Nullable ownership is intentional; do not infer ownership |
| `migrate_participant_milestones` | Uses the milestones table created during startup | Inserts one milestone per existing user if absent; fills missing `first_trade_at` from the earliest OPEN/CLOSED trade's `opened_at` or `created_at` for accounts owned by that user | Idempotent insert and deterministic historical backfill |
| `migrate_account_risk_profiles` | Adds `risk_profile` when absent | Assigns STARTER below 5,000; STANDARD below 25,000; PREMIUM otherwise, but only where profile is null or empty | Classification policy must be retained or explicitly versioned; existing non-empty choices must survive |
| `migrate_copy_execution_leases` | Adds `lease_token` and `lease_expires_at` when absent | Marks legacy PENDING rows with no lease token as expired at migration time | Do not claim a lease for a worker; preserve recoverability |
| `seed_strategy_knowledge` | Uses the strategy-knowledge table created during startup | Inserts 12 stable built-in strategy reference records with `INSERT OR IGNORE`; they are `BUILTIN_REFERENCE` and `UNVALIDATED` | Stable IDs, idempotence and evidence status must be preserved |
| Safety singleton seed | Uses `system_safety_state` | Inserts singleton ID 1 with emergency stop off only if absent | Never overwrite an existing emergency-stop state |

## Other schema objects created in startup

- 14 application tables are part of the captured SQLite inventory.
- 12 named indexes are represented in the staged SQLAlchemy metadata.
- Six append-only triggers protect calendar source records, decisions and audit history. Their portability requirements are recorded in [the trigger portability contract](append-only-trigger-portability-contract.md).
- SQLite-specific email `NOCASE` uniqueness and INTEGER PRIMARY KEY rowid behaviour are tested separately.
- Foreign-key enforcement is enabled on application connections.

## Required Alembic conversion rules

1. Assign each schema change and data backfill an explicit, ordered revision with a stable revision ID.
2. Separate DDL from data backfills where practical, and document transaction assumptions for the selected database engine.
3. Make every data transformation idempotent or guard it with an explicit migration version/state.
4. Preserve the current semantics for legacy accounts with unknown ownership; never guess the owner.
5. Preserve historical trade P&L. Do not fabricate old spread, commission, swap or other cost values.
6. Preserve existing non-empty risk profiles; any future reclassification must be a separately approved data migration.
7. Seed the safety singleton without resetting an existing emergency-stop value.
8. Seed built-in strategy references without promoting their evidence status or overwriting user-managed records.
9. Preserve lease recovery semantics for pending copy executions.
10. Prove upgrade and rollback/re-upgrade on disposable copies containing representative legacy rows.

## Non-reversibility and downgrade policy

Several backfills add information to previously unpopulated columns. A downgrade must not erase participant history or trade records merely to reverse a schema change. Where a safe inverse is impossible, the revision must use a documented non-destructive downgrade policy (or be explicitly marked irreversible) rather than deleting or guessing at historical values.

## Current limitation

This inventory is a review aid, not a claim that the Alembic migration path is ready. The staged migration environment has no registered revision and `target_metadata` remains unset. Do not generate or apply a baseline until the schema, trigger, seed, and data-transformation contracts have been fully reconciled and reviewed.
