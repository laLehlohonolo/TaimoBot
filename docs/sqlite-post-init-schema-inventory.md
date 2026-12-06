# TaimoBot SQLite post-initialisation schema inventory

**Source:** GitHub Actions artifact `taimobot-sqlite-schema-5764b36c8463687a5d6b8c0e0fbfde91b118e1dc`, captured from commit `5764b36c8463687a5d6b8c0e0fbfde91b118e1dc`.

**Purpose:** Structural reference for the schema produced by `database.init_db()` on a disposable database. This is not a migration script and does not authorise changes to participant data.

## Inventory totals

- 14 tables
- 107 columns
- 12 explicit named indexes (SQLite autoindexes for primary-key and unique constraints are additional)
- 6 triggers
- 13 declared foreign-key relationships
- SQLite `user_version = 0`; no Alembic baseline has been applied

## Tables and columns

### `auth_login_attempts` (4 columns; 0 foreign keys)

`email`, `attempts`, `window_started_at`, `locked_until`

### `auth_sessions` (4 columns; 1 foreign keys)

`token_hash`, `user_id`, `expires_at`, `created_at`

### `brain_session_calendar_audit` (6 columns; 1 foreign keys)

`audit_id`, `calendar_id`, `event_type`, `actor_user_id`, `details_json`, `created_at`

### `brain_session_calendar_decisions` (8 columns; 1 foreign keys)

`decision_id`, `calendar_id`, `actor_user_id`, `actor_email`, `decision`, `rationale`, `evidence_url`, `created_at`

### `brain_session_calendars` (11 columns; 0 foreign keys)

`calendar_id`, `provider`, `symbol`, `version`, `status`, `source_verified`, `admin_reviewed`, `submitted_by`, `reviewed_by`, `record_json`, `created_at`

### `copy_executions` (10 columns; 3 foreign keys)

`copy_execution_id`, `relationship_id`, `source_trade_id`, `copied_trade_id`, `status`, `failure_reason`, `created_at`, `updated_at`, `lease_token`, `lease_expires_at`

### `copy_relationships` (6 columns; 2 foreign keys)

`relationship_id`, `source_account_id`, `follower_account_id`, `status`, `created_at`, `updated_at`

### `paper_accounts` (6 columns; 1 foreign keys)

`account_id`, `owner_user_id`, `starting_balance`, `balance`, `risk_profile`, `created_at`

### `participant_milestones` (3 columns; 1 foreign keys)

`user_id`, `joined_at`, `first_trade_at`

### `position_groups` (7 columns; 1 foreign keys)

`group_id`, `account_id`, `symbol`, `side`, `status`, `created_at`, `closed_at`

### `strategy_knowledge` (12 columns; 1 foreign keys)

`strategy_id`, `owner_user_id`, `name`, `category`, `description`, `entry_logic`, `exit_logic`, `risk_notes`, `provenance`, `evidence_status`, `created_at`, `updated_at`

### `system_safety_state` (3 columns; 0 foreign keys)

`singleton_id`, `emergency_stop_active`, `updated_at`

### `trades` (23 columns; 1 foreign keys)

`trade_id`, `account_id`, `client_order_id`, `symbol`, `side`, `quantity`, `entry_price`, `stop_loss`, `take_profit`, `status`, `risk_amount`, `realized_pnl`, `opened_at`, `closed_at`, `created_at`, `position_group_id`, `copied_from_trade_id`, `copy_group_id`, `gross_realized_pnl`, `spread_cost`, `commission_cost`, `swap_cost`, `other_costs`

### `users` (4 columns; 0 foreign keys)

`user_id`, `email`, `password_hash`, `created_at`


## Explicit indexes

- `idx_auth_sessions_user`
- `idx_copy_executions_copied_trade`
- `idx_copy_executions_source_trade`
- `idx_copy_relationships_follower`
- `idx_copy_relationships_source`
- `idx_position_groups_account`
- `idx_strategy_knowledge_category`
- `idx_strategy_knowledge_owner`
- `idx_trades_account`
- `idx_trades_copy_group`
- `idx_trades_position_group`
- `idx_trades_status`

## Triggers

- `trg_brain_calendar_no_delete`
- `trg_brain_calendar_record_immutable`
- `trg_brain_session_calendar_audit_no_delete`
- `trg_brain_session_calendar_audit_no_update`
- `trg_brain_session_calendar_decisions_no_delete`
- `trg_brain_session_calendar_decisions_no_update`

## Migration safeguards

- This inventory is post-`init_db()`; it includes imperative additions and backfills performed after the initial table creation statements.
- `trades`, `paper_accounts`, and `copy_executions` include columns introduced by startup migration helpers.
- Calendar registry and audit protections rely on SQLite triggers. Equivalent protections must be designed and tested for each target database; SQLAlchemy metadata alone does not preserve trigger behaviour.
- A separate legacy-database fixture and upgrade/backfill comparison is still required.
- Do not autogenerate or apply an Alembic baseline until complete SQLAlchemy metadata and cross-dialect parity tests cover all tables, columns, constraints, indexes, foreign keys, and trigger-equivalent rules.
- No production database has been migrated or modified by this audit.
