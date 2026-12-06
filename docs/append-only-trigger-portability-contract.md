# Append-Only Trigger Portability Contract

**Status:** SQLite reference behaviour captured; non-SQLite implementations not yet built.  
**Working branch:** `database-portability-foundation`

## Purpose

The six SQLite triggers below protect source calendar records and their review/audit history from in-place alteration or deletion. These protections are part of the persistence contract, not incidental SQLite implementation details.

The SQLAlchemy table metadata does not represent these triggers. They must therefore be implemented explicitly in each engine's versioned migration and verified with behaviour-based integration tests before that engine can be called compatible.

## Required behaviour

| Trigger | Table | Protected operation | Required outcome |
|---|---|---|---|
| `trg_brain_calendar_record_immutable` | `brain_session_calendars` | Update of `record_json` | Reject the update |
| `trg_brain_calendar_no_delete` | `brain_session_calendars` | Delete | Reject the delete |
| `trg_brain_session_calendar_decisions_no_update` | `brain_session_calendar_decisions` | Update | Reject the update |
| `trg_brain_session_calendar_decisions_no_delete` | `brain_session_calendar_decisions` | Delete | Reject the delete |
| `trg_brain_session_calendar_audit_no_update` | `brain_session_calendar_audit` | Update | Reject the update |
| `trg_brain_session_calendar_audit_no_delete` | `brain_session_calendar_audit` | Delete | Reject the delete |

The SQLite implementation raises an integrity error and aborts the attempted statement. A compatible implementation must preserve statement rejection and transaction rollback semantics; silently ignoring a write or relying only on application-layer permissions is insufficient.

## Migration implementation requirements

1. Keep the SQLite trigger definitions in the SQLite migration path.
2. Add PostgreSQL trigger functions and triggers in a PostgreSQL-specific revision. Raise an exception on prohibited operations.
3. Add MySQL 8.4-compatible triggers in a MySQL-specific migration. Use a database error signal for prohibited operations and verify supported trigger syntax on the target server version.
4. For SQL Server, use set-based trigger logic that rejects prohibited statements and rolls back the transaction. Test multi-row statements; do not assume row-level trigger semantics.
5. Evaluate TiDB independently. Do not infer trigger compatibility from MySQL protocol compatibility; verify its supported trigger behaviour against the same contract.
6. Make trigger creation and removal explicit in upgrade/downgrade revisions. A downgrade must not silently leave the database without the protection or remove historical rows.
7. Test all six prohibited operations against each real target engine, including multi-row updates/deletes where the engine supports statement-level triggers.

## Verification gates

- The SQLite schema test asserts the exact six-trigger inventory, target table and protected event.
- The SQLite API/integration test attempts each prohibited operation and expects an integrity error.
- Each future database adapter must pass equivalent behaviour tests against a real disposable instance of that engine.
- Migration tests must prove that upgrading creates all protections and rollback/re-upgrade restores them correctly.
- No migration may rewrite, delete or otherwise mutate existing calendar source records, decisions or audit history.

## Current limitation

This document records the contract; it does not claim PostgreSQL, MySQL, SQL Server or TiDB support. The application remains on SQLite until dialect-specific migrations, runtime persistence integration, concurrency tests, backup/restore drills and the complete regression suite pass for a selected engine.
