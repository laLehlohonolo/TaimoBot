# TaimoBot SQLite field-level schema reference

**Captured from:** `database-portability-foundation`, commit `6c03b63c273c4c47ea45b500c4340fead46f7ed4`, GitHub Actions run #37.
**Purpose:** reviewed source for SQLAlchemy Core metadata and Alembic baseline design. Descriptive only; not executable migration SQL.

## Interpretation and migration cautions

- This is the schema after `database.init_db()` and its startup migrations on a fresh disposable database.
- SQLite reports `notnull=0` for rowid-backed primary-key columns in this schema. Do not blindly translate that flag into another dialect; explicitly test intended primary-key semantics.
- Preserve server defaults such as `CURRENT_TIMESTAMP`, numeric defaults, and quoted string defaults.
- The CREATE TABLE statements below are authoritative for CHECK and UNIQUE expressions that PRAGMA column metadata cannot fully describe.
- Calendar/history triggers are behavioral requirements and are not represented by ordinary SQLAlchemy table metadata.

## Table fields

| Table | Columns (SQLite type; * = NOT NULL; # = primary key) |
|---|---|
| `users` | `user_id` TEXT #; `email` TEXT * UNIQUE COLLATE NOCASE; `password_hash` TEXT *; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP |
| `participant_milestones` | `user_id` TEXT #; `joined_at` TEXT * DEFAULT CURRENT_TIMESTAMP; `first_trade_at` TEXT |
| `auth_login_attempts` | `email` TEXT #; `attempts` INTEGER * DEFAULT 0; `window_started_at` TEXT *; `locked_until` TEXT |
| `auth_sessions` | `token_hash` TEXT #; `user_id` TEXT *; `expires_at` TEXT *; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP |
| `paper_accounts` | `account_id` TEXT #; `owner_user_id` TEXT; `starting_balance` REAL * CHECK > 0; `balance` REAL * CHECK >= 0; `risk_profile` TEXT; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP |
| `trades` | `trade_id` TEXT #; `account_id` TEXT *; `client_order_id` TEXT * UNIQUE; `symbol` TEXT *; `side` TEXT * CHECK BUY/SELL; `quantity` REAL * CHECK > 0; `entry_price` REAL * CHECK > 0; `stop_loss` REAL * CHECK > 0; `take_profit` REAL; `status` TEXT * DEFAULT PENDING CHECK PENDING/OPEN/CLOSED/REJECTED; `risk_amount` REAL * CHECK >= 0; `realized_pnl` REAL * DEFAULT 0; `opened_at` TEXT; `closed_at` TEXT; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP; `position_group_id` TEXT; `copied_from_trade_id` TEXT; `copy_group_id` TEXT; `gross_realized_pnl` REAL; `spread_cost` REAL * DEFAULT 0; `commission_cost` REAL * DEFAULT 0; `swap_cost` REAL * DEFAULT 0; `other_costs` REAL * DEFAULT 0 |
| `position_groups` | `group_id` TEXT #; `account_id` TEXT *; `symbol` TEXT *; `side` TEXT * CHECK BUY/SELL; `status` TEXT * DEFAULT OPEN CHECK OPEN/CLOSED; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP; `closed_at` TEXT |
| `copy_relationships` | `relationship_id` TEXT #; `source_account_id` TEXT *; `follower_account_id` TEXT *; `status` TEXT * DEFAULT ACTIVE CHECK ACTIVE/PAUSED/STOPPED; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP; `updated_at` TEXT * DEFAULT CURRENT_TIMESTAMP |
| `copy_executions` | `copy_execution_id` TEXT #; `relationship_id` TEXT *; `source_trade_id` TEXT *; `copied_trade_id` TEXT; `status` TEXT * DEFAULT PENDING CHECK PENDING/COPIED/FAILED/CLOSED; `failure_reason` TEXT; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP; `updated_at` TEXT * DEFAULT CURRENT_TIMESTAMP; `lease_token` TEXT; `lease_expires_at` TEXT |
| `system_safety_state` | `singleton_id` INTEGER # CHECK = 1; `emergency_stop_active` INTEGER * DEFAULT 0 CHECK 0/1; `updated_at` TEXT * DEFAULT CURRENT_TIMESTAMP |
| `strategy_knowledge` | `strategy_id` TEXT #; `owner_user_id` TEXT; `name` TEXT *; `category` TEXT *; `description` TEXT *; `entry_logic` TEXT *; `exit_logic` TEXT *; `risk_notes` TEXT *; `provenance` TEXT * DEFAULT USER_SUBMITTED; `evidence_status` TEXT * DEFAULT UNVALIDATED CHECK UNVALIDATED/BACKTESTED/PAPER_TESTED/VALIDATED/RETIRED; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP; `updated_at` TEXT * DEFAULT CURRENT_TIMESTAMP |
| `brain_session_calendars` | `calendar_id` TEXT #; `provider` TEXT *; `symbol` TEXT *; `version` INTEGER * CHECK > 0; `status` TEXT *; `source_verified` INTEGER * DEFAULT 0 CHECK 0/1; `admin_reviewed` INTEGER * DEFAULT 0 CHECK 0/1; `submitted_by` TEXT *; `reviewed_by` TEXT; `record_json` TEXT *; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP |
| `brain_session_calendar_decisions` | `decision_id` TEXT #; `calendar_id` TEXT *; `actor_user_id` TEXT *; `actor_email` TEXT *; `decision` TEXT * CHECK VERIFY_SOURCE/APPROVE_CALENDAR/REJECT_CALENDAR; `rationale` TEXT *; `evidence_url` TEXT *; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP |
| `brain_session_calendar_audit` | `audit_id` TEXT #; `calendar_id` TEXT *; `event_type` TEXT *; `actor_user_id` TEXT *; `details_json` TEXT *; `created_at` TEXT * DEFAULT CURRENT_TIMESTAMP |

## Foreign keys

| Child | Column | Parent | ON DELETE |
|---|---|---|---|
| participant_milestones | user_id | users.user_id | CASCADE |
| auth_sessions | user_id | users.user_id | CASCADE |
| paper_accounts | owner_user_id | users.user_id | NO ACTION |
| trades | account_id | paper_accounts.account_id | NO ACTION |
| position_groups | account_id | paper_accounts.account_id | NO ACTION |
| copy_relationships | source_account_id | paper_accounts.account_id | NO ACTION |
| copy_relationships | follower_account_id | paper_accounts.account_id | NO ACTION |
| copy_executions | relationship_id | copy_relationships.relationship_id | NO ACTION |
| copy_executions | source_trade_id | trades.trade_id | NO ACTION |
| copy_executions | copied_trade_id | trades.trade_id | NO ACTION |
| strategy_knowledge | owner_user_id | users.user_id | CASCADE |
| brain_session_calendar_decisions | calendar_id | brain_session_calendars.calendar_id | NO ACTION |
| brain_session_calendar_audit | calendar_id | brain_session_calendars.calendar_id | NO ACTION |

## Named indexes

- `idx_auth_sessions_user` — auth_sessions(user_id)
- `idx_copy_relationships_source` — copy_relationships(source_account_id, status)
- `idx_copy_relationships_follower` — copy_relationships(follower_account_id, status)
- `idx_copy_executions_source_trade` — copy_executions(source_trade_id)
- `idx_copy_executions_copied_trade` — copy_executions(copied_trade_id)
- `idx_trades_account` — trades(account_id)
- `idx_trades_status` — trades(status)
- `idx_strategy_knowledge_owner` — strategy_knowledge(owner_user_id, created_at)
- `idx_strategy_knowledge_category` — strategy_knowledge(category, evidence_status)
- `idx_trades_position_group` — trades(position_group_id)
- `idx_trades_copy_group` — trades(copy_group_id)
- `idx_position_groups_account` — position_groups(account_id)

## Append-only trigger requirements

| Trigger | Required behavior |
|---|---|
| `trg_brain_calendar_record_immutable` | Reject updates to `brain_session_calendars.record_json` |
| `trg_brain_calendar_no_delete` | Reject deletion from `brain_session_calendars` |
| `trg_brain_session_calendar_decisions_no_update` | Reject updates to decision history |
| `trg_brain_session_calendar_decisions_no_delete` | Reject deletion from decision history |
| `trg_brain_session_calendar_audit_no_update` | Reject updates to audit history |
| `trg_brain_session_calendar_audit_no_delete` | Reject deletion from audit history |

## Migration gate

Before an Alembic baseline is created or applied, SQLAlchemy metadata must model every column, primary key, unique constraint, CHECK constraint, foreign key, and named index. Dedicated parity tests must compare the metadata to a fresh initialized SQLite database. Equivalent append-only protections must be implemented and tested separately for each target dialect. Keep the current SQLite runtime unchanged until all parity, migration, rollback, and persistence gates pass.
