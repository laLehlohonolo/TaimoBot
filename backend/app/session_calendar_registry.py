"""Persistent, append-only administrator review for instrument session calendars.

A reviewed calendar remains advisory metadata. This module never changes
trading hours, backtest eligibility, or execution authorization.
"""
import json
from uuid import uuid4

from .session_calendars import validate_session_calendar_record


def init_session_calendar_registry(connection):
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS brain_session_calendars (
            calendar_id TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            symbol TEXT NOT NULL,
            version INTEGER NOT NULL CHECK (version > 0),
            record_json TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(provider, symbol, version)
        );
        CREATE TABLE IF NOT EXISTS brain_session_calendar_decisions (
            decision_id TEXT PRIMARY KEY,
            calendar_id TEXT NOT NULL,
            decision TEXT NOT NULL CHECK (decision IN ('VERIFY_SOURCE', 'APPROVE_CALENDAR')),
            rationale TEXT NOT NULL,
            evidence_url TEXT NOT NULL,
            decided_by TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(calendar_id) REFERENCES brain_session_calendars(calendar_id)
        );
        CREATE INDEX IF NOT EXISTS idx_brain_session_calendar_decisions
            ON brain_session_calendar_decisions(calendar_id, created_at, decision_id);
        CREATE TABLE IF NOT EXISTS brain_session_calendar_audit (
            event_id TEXT PRIMARY KEY,
            calendar_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            actor_user_id TEXT NOT NULL,
            details_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(calendar_id) REFERENCES brain_session_calendars(calendar_id)
        );
        CREATE TRIGGER IF NOT EXISTS brain_session_calendars_no_update
        BEFORE UPDATE ON brain_session_calendars
        BEGIN SELECT RAISE(ABORT, 'session calendar records are append-only'); END;
        CREATE TRIGGER IF NOT EXISTS brain_session_calendars_no_delete
        BEFORE DELETE ON brain_session_calendars
        BEGIN SELECT RAISE(ABORT, 'session calendar records are append-only'); END;
        CREATE TRIGGER IF NOT EXISTS brain_session_calendar_decisions_no_update
        BEFORE UPDATE ON brain_session_calendar_decisions
        BEGIN SELECT RAISE(ABORT, 'session calendar decisions are append-only'); END;
        CREATE TRIGGER IF NOT EXISTS brain_session_calendar_decisions_no_delete
        BEFORE DELETE ON brain_session_calendar_decisions
        BEGIN SELECT RAISE(ABORT, 'session calendar decisions are append-only'); END;
        CREATE TRIGGER IF NOT EXISTS brain_session_calendar_audit_no_update
        BEFORE UPDATE ON brain_session_calendar_audit
        BEGIN SELECT RAISE(ABORT, 'session calendar audit is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS brain_session_calendar_audit_no_delete
        BEFORE DELETE ON brain_session_calendar_audit
        BEGIN SELECT RAISE(ABORT, 'session calendar audit is append-only'); END;
    """)


def _decision_rows(connection, calendar_id):
    rows = connection.execute(
        """SELECT decision_id, decision, rationale, evidence_url,
                  decided_by, created_at
           FROM brain_session_calendar_decisions
           WHERE calendar_id = ?
           ORDER BY created_at, decision_id""",
        (calendar_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _calendar_response(connection, row):
    record = json.loads(row["record_json"])
    decisions = _decision_rows(connection, row["calendar_id"])
    verification = next((d for d in decisions if d["decision"] == "VERIFY_SOURCE"), None)
    approval = next((d for d in decisions if d["decision"] == "APPROVE_CALENDAR"), None)
    record.update({
        "calendar_id": row["calendar_id"],
        "version": row["version"],
        "decisions": decisions,
        "source_verified": verification is not None,
        "admin_reviewed": approval is not None,
        "status": "APPROVED" if approval else (
            "PENDING_ADMIN_REVIEW" if verification else "PENDING_SOURCE_VERIFICATION"
        ),
        # Review is not integration approval and cannot activate any trading feature.
        "session_calendar_applied": False,
        "session_adjusted_coverage_available": False,
        "backtest_eligible": False,
        "execution_eligible": False,
    })
    return record


def create_calendar(connection, payload, actor_user_id):
    connection.execute("BEGIN IMMEDIATE")
    version_row = connection.execute(
        """SELECT COALESCE(MAX(version), 0) AS current_version
           FROM brain_session_calendars WHERE provider = ? AND symbol = ?""",
        (payload["provider"].strip(), payload["symbol"].strip().upper()),
    ).fetchone()
    version = int(version_row["current_version"]) + 1
    candidate = {
        **payload,
        "submitted_by": actor_user_id,
        "version": version,
    }
    validated = validate_session_calendar_record(candidate)
    calendar_id = str(uuid4())
    stored = {
        key: value for key, value in validated.items()
        if key not in {
            "status", "source_verified", "admin_reviewed",
            "session_calendar_applied", "session_adjusted_coverage_available",
            "backtest_eligible", "execution_eligible",
        }
    }
    connection.execute(
        """INSERT INTO brain_session_calendars
           (calendar_id, provider, symbol, version, record_json, created_by)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (calendar_id, validated["provider"], validated["symbol"], version,
         json.dumps(stored, sort_keys=True, separators=(",", ":")), actor_user_id),
    )
    connection.execute(
        """INSERT INTO brain_session_calendar_audit
           (event_id, calendar_id, event_type, actor_user_id, details_json)
           VALUES (?, ?, 'CALENDAR_SUBMITTED', ?, ?)""",
        (str(uuid4()), calendar_id, actor_user_id,
         json.dumps({"version": version, "symbol": validated["symbol"]}, sort_keys=True)),
    )
    row = connection.execute(
        "SELECT * FROM brain_session_calendars WHERE calendar_id = ?", (calendar_id,)
    ).fetchone()
    return _calendar_response(connection, row)


def list_calendars(connection):
    rows = connection.execute(
        """SELECT * FROM brain_session_calendars
           ORDER BY created_at DESC, calendar_id DESC"""
    ).fetchall()
    return [_calendar_response(connection, row) for row in rows]


def get_calendar(connection, calendar_id):
    row = connection.execute(
        "SELECT * FROM brain_session_calendars WHERE calendar_id = ?", (calendar_id,)
    ).fetchone()
    return _calendar_response(connection, row) if row else None


def record_calendar_decision(connection, calendar_id, decision, rationale, evidence_url, actor_user_id):
    connection.execute("BEGIN IMMEDIATE")
    calendar = connection.execute(
        "SELECT * FROM brain_session_calendars WHERE calendar_id = ?", (calendar_id,)
    ).fetchone()
    if calendar is None:
        return None
    prior = _decision_rows(connection, calendar_id)
    verification = next((d for d in prior if d["decision"] == "VERIFY_SOURCE"), None)
    approval = next((d for d in prior if d["decision"] == "APPROVE_CALENDAR"), None)
    if decision == "VERIFY_SOURCE":
        if verification is not None:
            raise ValueError("Source verification has already been recorded.")
    elif decision == "APPROVE_CALENDAR":
        if verification is None:
            raise ValueError("Source verification is required before approval.")
        if verification["decided_by"] == actor_user_id:
            raise PermissionError("A different administrator must approve the calendar.")
        if approval is not None:
            raise ValueError("Calendar approval has already been recorded.")
    else:
        raise ValueError("Unsupported calendar decision.")
    decision_id = str(uuid4())
    connection.execute(
        """INSERT INTO brain_session_calendar_decisions
           (decision_id, calendar_id, decision, rationale, evidence_url, decided_by)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (decision_id, calendar_id, decision, rationale, evidence_url, actor_user_id),
    )
    connection.execute(
        """INSERT INTO brain_session_calendar_audit
           (event_id, calendar_id, event_type, actor_user_id, details_json)
           VALUES (?, ?, ?, ?, ?)""",
        (str(uuid4()), calendar_id, decision, actor_user_id,
         json.dumps({"decision_id": decision_id, "evidence_url": evidence_url}, sort_keys=True)),
    )
    return get_calendar(connection, calendar_id)
