"""Append-only execution lifecycle evidence for paper trading."""
import json
import uuid


EVENT_TYPES = frozenset({
    "ORDER_ACCEPTED",
    "RISK_APPROVED",
    "POSITION_OPENED",
    "POSITION_CLOSED",
    "POSITION_GROUP_CLOSED",
})


def append_execution_event(
    connection, event_type, account_id, payload,
    trade_id=None, client_order_id=None, group_id=None
):
    """Append a lifecycle event inside the caller's active DB transaction."""
    kind = str(event_type).strip().upper()
    if kind not in EVENT_TYPES:
        raise ValueError("Unsupported execution event type.")
    if not account_id:
        raise ValueError("Execution event account ID is required.")
    if not isinstance(payload, dict):
        raise ValueError("Execution event payload must be an object.")

    event_id = str(uuid.uuid4())
    serialized = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    cursor = connection.execute(
        """
        INSERT INTO execution_events (
            event_id, event_type, account_id, trade_id,
            client_order_id, group_id, payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id, kind, str(account_id), trade_id,
            client_order_id, group_id, serialized
        ),
    )
    return {"event_id": event_id, "sequence": cursor.lastrowid}


def list_execution_events(account_id, limit=100, before_sequence=None):
    """Read a bounded page of account history in ascending lifecycle order."""
    from .database import get_connection

    account = str(account_id).strip()
    if not account:
        raise ValueError("Account ID is required.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise ValueError("Limit must be an integer from 1 to 1000.")
    if before_sequence is not None and (
        isinstance(before_sequence, bool)
        or not isinstance(before_sequence, int)
        or before_sequence < 1
    ):
        raise ValueError("before_sequence must be a positive integer.")

    with get_connection() as connection:
        if before_sequence is None:
            rows = connection.execute(
                """
                SELECT sequence, event_id, event_type, account_id,
                       trade_id, client_order_id, group_id,
                       payload_json, created_at
                FROM execution_events
                WHERE account_id = ?
                ORDER BY sequence DESC
                LIMIT ?
                """,
                (account, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT sequence, event_id, event_type, account_id,
                       trade_id, client_order_id, group_id,
                       payload_json, created_at
                FROM execution_events
                WHERE account_id = ? AND sequence < ?
                ORDER BY sequence DESC
                LIMIT ?
                """,
                (account, before_sequence, limit),
            ).fetchall()

    events = []
    for row in reversed(rows):
        event = dict(row)
        event["payload"] = json.loads(event.pop("payload_json"))
        events.append(event)
    return events
