"""Persistent, administrator-only strategy research library.

Reference techniques and administrator research notes are unvalidated knowledge,
not validated trading signals or executable strategies.
"""

import uuid

from .database import get_connection


def list_strategies():
    """Return the complete strategy research library to an authorized caller."""
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT strategy_id, owner_user_id, name, category, description,
                   entry_logic, exit_logic, risk_notes, provenance,
                   evidence_status, created_at, updated_at
            FROM strategy_knowledge
            ORDER BY
                CASE WHEN owner_user_id IS NULL THEN 0 ELSE 1 END,
                category, name
            """
        ).fetchall()
    return {
        "count": len(rows),
        "strategies": [dict(row) for row in rows]
    }


def create_strategy(admin_user_id, payload):
    """Store an administrator research note without validating or activating it."""
    strategy_id = "strat_" + uuid.uuid4().hex
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO strategy_knowledge (
                strategy_id, owner_user_id, name, category, description,
                entry_logic, exit_logic, risk_notes, provenance,
                evidence_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ADMIN_RESEARCH', 'UNVALIDATED')
            """,
            (
                strategy_id, admin_user_id, payload["name"], payload["category"],
                payload["description"], payload["entry_logic"],
                payload["exit_logic"], payload["risk_notes"]
            )
        )
        row = connection.execute(
            """
            SELECT strategy_id, owner_user_id, name, category, description,
                   entry_logic, exit_logic, risk_notes, provenance,
                   evidence_status, created_at, updated_at
            FROM strategy_knowledge
            WHERE strategy_id = ?
            """,
            (strategy_id,)
        ).fetchone()
    return dict(row)


def get_strategy(strategy_id):
    """Return a strategy record; authorization is enforced at the API boundary."""
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT strategy_id, owner_user_id, name, category, description,
                   entry_logic, exit_logic, risk_notes, provenance,
                   evidence_status, created_at, updated_at
            FROM strategy_knowledge
            WHERE strategy_id = ?
            """,
            (strategy_id,)
        ).fetchone()
    return dict(row) if row is not None else None
