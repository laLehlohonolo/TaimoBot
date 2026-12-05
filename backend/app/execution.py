import json
import re
import uuid
from contextlib import contextmanager

from .database import get_connection
from .risk import (
    calculate_position_size,
    validate_positive_number,
    get_risk_profile
)
from .safety import require_trading_enabled
from .event_ledger import append_execution_event


DEFAULT_SYMBOL = "XAUUSD"


class IdempotencyConflictError(ValueError):
    """A client order key was reused for a different paper order."""


@contextmanager
def transaction():
    """Execute database changes atomically."""
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def validate_symbol(symbol):
    """Validate and normalize a trading instrument symbol."""
    value = str(symbol).strip().upper()

    if not value:
        raise ValueError("Instrument symbol is required.")

    if len(value) > 30:
        raise ValueError("Instrument symbol is too long.")

    if not re.fullmatch(r"[A-Z0-9._/-]+", value):
        raise ValueError(
            "Instrument symbol contains invalid characters."
        )

    return value


def create_paper_account(account_id, starting_balance, owner_user_id=None):
    account_id = str(account_id).strip()

    balance = validate_positive_number(
        starting_balance, "Starting balance"
    )

    if not account_id:
        raise ValueError("Account ID is required.")

    profile = get_risk_profile(balance)

    with transaction() as connection:
        existing = connection.execute(
            """
            SELECT account_id
            FROM paper_accounts
            WHERE account_id = ?
            """,
            (account_id,)
        ).fetchone()

        if existing:
            raise ValueError("Account already exists.")

        connection.execute(
            """
            INSERT INTO paper_accounts
            (
                account_id,
                owner_user_id,
                starting_balance,
                balance,
                risk_profile
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                account_id,
                owner_user_id,
                balance,
                balance,
                profile["profile"]
            )
        )

    return {
        "account_id": account_id,
        "starting_balance": balance,
        "balance": balance,
        "risk_profile": profile["profile"],
        "per_trade_risk_percent": profile["risk_percent"],
        "maximum_combined_risk_percent": 1.0,
        "mode": "paper_trading"
    }


def get_open_risk(connection, account_id):
    """Return total reserved risk across all open instruments."""
    result = connection.execute(
        """
        SELECT COALESCE(SUM(risk_amount), 0) AS total_open_risk
        FROM trades
        WHERE account_id = ?
          AND status = 'OPEN'
        """,
        (account_id,)
    ).fetchone()

    return float(result["total_open_risk"])


def create_position_group(account_id, symbol, side):
    """Create a group for related positions in one instrument."""
    account_id = str(account_id).strip()
    symbol = validate_symbol(symbol)
    side = str(side).strip().upper()

    if not account_id:
        raise ValueError("Account ID is required.")

    if side not in ("BUY", "SELL"):
        raise ValueError("Side must be BUY or SELL.")

    group_id = str(uuid.uuid4())

    with transaction() as connection:
        account = connection.execute(
            """
            SELECT account_id
            FROM paper_accounts
            WHERE account_id = ?
            """,
            (account_id,)
        ).fetchone()

        if account is None:
            raise ValueError("Paper account not found.")

        connection.execute(
            """
            INSERT INTO position_groups (
                group_id,
                account_id,
                symbol,
                side,
                status
            )
            VALUES (?, ?, ?, ?, 'OPEN')
            """,
            (group_id, account_id, symbol, side)
        )

    return {
        "group_id": group_id,
        "account_id": account_id,
        "symbol": symbol,
        "side": side,
        "status": "OPEN",
        "mode": "paper_trading"
    }


def get_position_group(group_id):
    """Return combined statistics for an open or closed group."""
    group_id = str(group_id).strip()

    if not group_id:
        raise ValueError("Position group ID is required.")

    with get_connection() as connection:
        group = connection.execute(
            """
            SELECT *
            FROM position_groups
            WHERE group_id = ?
            """,
            (group_id,)
        ).fetchone()

        if group is None:
            raise ValueError("Position group not found.")

        statistics = connection.execute(
            """
            SELECT
                COUNT(*) AS total_positions,
                SUM(CASE WHEN status = 'OPEN' THEN 1 ELSE 0 END)
                    AS open_positions,
                SUM(CASE WHEN status = 'CLOSED' THEN 1 ELSE 0 END)
                    AS closed_positions,
                COALESCE(
                    SUM(
                        CASE WHEN status = 'OPEN'
                        THEN quantity ELSE 0 END
                    ), 0
                ) AS combined_quantity,
                COALESCE(
                    SUM(
                        CASE WHEN status = 'OPEN'
                        THEN quantity * entry_price ELSE 0 END
                    ), 0
                ) AS weighted_entry_total,
                COALESCE(
                    SUM(
                        CASE WHEN status = 'OPEN'
                        THEN risk_amount ELSE 0 END
                    ), 0
                ) AS combined_open_risk,
                COALESCE(SUM(realized_pnl), 0) AS realized_pnl
            FROM trades
            WHERE position_group_id = ?
            """,
            (group_id,)
        ).fetchone()

    quantity = float(statistics["combined_quantity"])
    weighted_total = float(statistics["weighted_entry_total"])

    average_entry = (
        weighted_total / quantity if quantity > 0 else 0
    )

    return {
        "group_id": group["group_id"],
        "account_id": group["account_id"],
        "symbol": group["symbol"],
        "side": group["side"],
        "status": group["status"],
        "total_positions": statistics["total_positions"],
        "open_positions": statistics["open_positions"],
        "closed_positions": statistics["closed_positions"],
        "combined_quantity": round(quantity, 8),
        "weighted_average_entry": round(average_entry, 8),
        "combined_open_risk": round(
            float(statistics["combined_open_risk"]), 2
        ),
        "realized_pnl": round(
            float(statistics["realized_pnl"]), 2
        ),
        "mode": "paper_trading"
    }


def open_paper_trade(
    account_id,
    client_order_id,
    side,
    entry_price,
    stop_loss,
    risk_percent=None,
    take_profit=None,
    symbol=DEFAULT_SYMBOL,
    position_group_id=None,
    copy_source_trade_id=None,
    copy_relationship_id=None,
    copy_execution_token=None
):
    """
    Open a paper trade using the account's assigned risk profile.

    The supplied risk_percent is deliberately ignored.
    Participants cannot override their assigned risk allowance.
    """

    account_id = str(account_id).strip()
    client_order_id = str(client_order_id).strip()
    side = str(side).upper().strip()
    symbol = validate_symbol(symbol)

    if not account_id or not client_order_id:
        raise ValueError("Account ID and order ID are required.")

    if side not in ("BUY", "SELL"):
        raise ValueError("Side must be BUY or SELL.")

    entry = validate_positive_number(
        entry_price, "Entry price"
    )
    stop = validate_positive_number(
        stop_loss, "Stop loss"
    )

    target = None

    if take_profit is not None:
        target = validate_positive_number(
            take_profit, "Take profit"
        )

        if side == "BUY" and target <= entry:
            raise ValueError(
                "BUY take profit must be above entry."
            )

        if side == "SELL" and target >= entry:
            raise ValueError(
                "SELL take profit must be below entry."
            )

    if position_group_id is not None:
        position_group_id = str(position_group_id).strip()

        if not position_group_id:
            raise ValueError("Position group ID cannot be empty.")

    if (copy_source_trade_id is None) != (copy_relationship_id is None):
        raise ValueError("Copy source trade and relationship must be supplied together.")

    if copy_source_trade_id is not None:
        copy_source_trade_id = str(copy_source_trade_id).strip()
        copy_relationship_id = str(copy_relationship_id).strip()
        copy_execution_token = str(copy_execution_token or "").strip()
        if not copy_source_trade_id or not copy_relationship_id or not copy_execution_token:
            raise ValueError("Copy source, relationship, and execution lease token are required.")
    elif copy_execution_token is not None:
        raise ValueError("Copy execution lease token requires a copy source and relationship.")

    with transaction() as connection:
        if copy_source_trade_id is not None:
            source_copy = connection.execute(
                """
                SELECT t.status, t.account_id, cr.follower_account_id
                FROM trades AS t
                JOIN copy_relationships AS cr
                  ON cr.relationship_id = ?
                JOIN copy_executions AS ce
                  ON ce.relationship_id = cr.relationship_id
                 AND ce.source_trade_id = t.trade_id
                WHERE t.trade_id = ?
                  AND cr.status = 'ACTIVE'
                  AND cr.source_account_id = t.account_id
                  AND ce.status = 'PENDING'
                  AND ce.lease_token = ?
                  AND datetime(ce.lease_expires_at) > CURRENT_TIMESTAMP
                """,
                (copy_relationship_id, copy_source_trade_id, copy_execution_token)
            ).fetchone()
            if (
                source_copy is None
                or source_copy["status"] != "OPEN"
                or source_copy["follower_account_id"] != account_id
            ):
                raise ValueError(
                    "Copy rejected: source trade must remain open, the "
                    "copy relationship must remain active, and the current "
                    "execution lease token must remain valid through execution."
                )

        duplicate = connection.execute(
            """
            SELECT *
            FROM trades
            WHERE client_order_id = ?
            """,
            (client_order_id,)
        ).fetchone()

        if duplicate:
            same_order = (
                duplicate["account_id"] == account_id
                and duplicate["symbol"] == symbol
                and duplicate["side"] == side
                and float(duplicate["entry_price"]) == entry
                and float(duplicate["stop_loss"]) == stop
                and (
                    (duplicate["take_profit"] is None and target is None)
                    or (
                        duplicate["take_profit"] is not None
                        and target is not None
                        and float(duplicate["take_profit"]) == target
                    )
                )
                and duplicate["position_group_id"] == position_group_id
                and duplicate["copied_from_trade_id"] == copy_source_trade_id
            )
            if not same_order:
                raise IdempotencyConflictError(
                    "Client order ID has already been used for a different order."
                )

            risk_event = connection.execute(
                """
                SELECT payload_json
                FROM execution_events
                WHERE trade_id = ?
                  AND event_type = 'RISK_APPROVED'
                ORDER BY sequence
                LIMIT 1
                """,
                (duplicate["trade_id"],)
            ).fetchone()
            if risk_event is None:
                raise IdempotencyConflictError(
                    "This order already exists, but its original result "
                    "cannot be safely replayed."
                )

            risk_evidence = json.loads(risk_event["payload_json"])
            account_evidence = connection.execute(
                """
                SELECT starting_balance
                FROM paper_accounts
                WHERE account_id = ?
                """,
                (account_id,)
            ).fetchone()
            maximum_risk_percent = risk_evidence["maximum_risk_percent"]
            total_open_risk = risk_evidence["open_risk_after"]
            maximum_risk_amount = (
                float(account_evidence["starting_balance"])
                * maximum_risk_percent / 100
            )
            return {
                "trade_id": duplicate["trade_id"],
                "account_id": account_id,
                "client_order_id": client_order_id,
                "symbol": symbol,
                "side": side,
                "quantity": float(duplicate["quantity"]),
                "entry_price": entry,
                "stop_loss": stop,
                "take_profit": target,
                "position_group_id": position_group_id,
                "risk_profile": risk_evidence["risk_profile"],
                "risk_percent": risk_evidence["risk_percent"],
                "risk_amount": float(duplicate["risk_amount"]),
                "current_open_risk": risk_evidence["open_risk_before"],
                "total_open_risk": total_open_risk,
                "remaining_risk": risk_evidence.get(
                    "remaining_risk",
                    max(0.0, maximum_risk_amount - total_open_risk)
                ),
                "maximum_risk_percent": maximum_risk_percent,
                "status": duplicate["status"],
                "mode": "paper_trading",
                "idempotent_replay": True,
            }

        # Revalidate the safety state at the commit boundary for new orders.
        require_trading_enabled()

        account = connection.execute(
            """
            SELECT
                balance,
                starting_balance,
                risk_profile,
                owner_user_id
            FROM paper_accounts
            WHERE account_id = ?
            """,
            (account_id,)
        ).fetchone()

        if account is None:
            raise ValueError("Paper account not found.")

        assigned_profile = get_risk_profile(
            account["starting_balance"]
        )

        if account["risk_profile"] != assigned_profile["profile"]:
            raise ValueError(
                "Account risk profile does not match its "
                "original funding. Account requires review."
            )

        assigned_risk_percent = assigned_profile["risk_percent"]

        if position_group_id is not None:
            group = connection.execute(
                """
                SELECT *
                FROM position_groups
                WHERE group_id = ?
                """,
                (position_group_id,)
            ).fetchone()

            if group is None:
                raise ValueError("Position group not found.")

            if group["status"] != "OPEN":
                raise ValueError("Position group is not open.")

            if group["account_id"] != account_id:
                raise ValueError(
                    "Position group belongs to another account."
                )

            if group["symbol"] != symbol:
                raise ValueError(
                    "Position group instrument does not match."
                )

            if group["side"] != side:
                raise ValueError(
                    "Position group direction does not match."
                )

        current_open_risk = get_open_risk(
            connection, account_id
        )

        risk = calculate_position_size(
            account_balance=account["balance"],
            entry_price=entry,
            stop_loss=stop,
            risk_percent=assigned_risk_percent,
            side=side,
            current_open_risk=current_open_risk
        )

        trade_id = str(uuid.uuid4())

        connection.execute(
            """
            INSERT INTO trades (
                trade_id,
                account_id,
                client_order_id,
                symbol,
                side,
                quantity,
                entry_price,
                stop_loss,
                take_profit,
                status,
                risk_amount,
                opened_at,
                position_group_id,
                copied_from_trade_id
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?,
                'OPEN', ?, CURRENT_TIMESTAMP, ?, ?
            )
            """,
            (
                trade_id,
                account_id,
                client_order_id,
                symbol,
                side,
                risk["position_size"],
                entry,
                stop,
                target,
                risk["risk_amount"],
                position_group_id,
                copy_source_trade_id
            )
        )

        append_execution_event(
            connection, "ORDER_ACCEPTED", account_id,
            {
                "symbol": symbol,
                "side": side,
                "entry_price": entry,
                "stop_loss": stop,
                "take_profit": target,
                "position_group_id": position_group_id,
                "copied_from_trade_id": copy_source_trade_id,
            },
            trade_id=trade_id,
            client_order_id=client_order_id,
            group_id=position_group_id,
        )
        append_execution_event(
            connection, "RISK_APPROVED", account_id,
            {
                "risk_profile": assigned_profile["profile"],
                "risk_percent": assigned_risk_percent,
                "risk_amount": risk["risk_amount"],
                "open_risk_before": risk["current_open_risk"],
                "open_risk_after": risk["projected_total_open_risk"],
                "maximum_risk_percent": risk["maximum_risk_percent"],
                "remaining_risk": risk["remaining_risk_after_trade"],
                "quantity": risk["position_size"],
            },
            trade_id=trade_id,
            client_order_id=client_order_id,
            group_id=position_group_id,
        )
        append_execution_event(
            connection, "POSITION_OPENED", account_id,
            {
                "symbol": symbol,
                "side": side,
                "quantity": risk["position_size"],
                "entry_price": entry,
                "risk_amount": risk["risk_amount"],
                "status": "OPEN",
                "mode": "paper_trading",
            },
            trade_id=trade_id,
            client_order_id=client_order_id,
            group_id=position_group_id,
        )

        if account["owner_user_id"]:
            connection.execute(
                """
                UPDATE participant_milestones
                SET first_trade_at = COALESCE(first_trade_at, CURRENT_TIMESTAMP)
                WHERE user_id = ?
                """,
                (account["owner_user_id"],)
            )

    return {
        "trade_id": trade_id,
        "account_id": account_id,
        "client_order_id": client_order_id,
        "symbol": symbol,
        "side": side,
        "quantity": risk["position_size"],
        "entry_price": entry,
        "stop_loss": stop,
        "take_profit": target,
        "position_group_id": position_group_id,
        "risk_profile": assigned_profile["profile"],
        "risk_percent": assigned_risk_percent,
        "risk_amount": risk["risk_amount"],
        "current_open_risk": risk["current_open_risk"],
        "total_open_risk": risk["projected_total_open_risk"],
        "remaining_risk": risk["remaining_risk_after_trade"],
        "maximum_risk_percent": risk["maximum_risk_percent"],
        "status": "OPEN",
        "mode": "paper_trading"
    }


def _calculate_trade_pnl(trade, exit_value):
    if trade["side"] == "BUY":
        return (
            exit_value - trade["entry_price"]
        ) * trade["quantity"]

    return (
        trade["entry_price"] - exit_value
    ) * trade["quantity"]


def close_paper_trade(trade_id, exit_price):
    """Close one position and update its group if it was the last leg."""
    trade_id = str(trade_id).strip()

    exit_value = validate_positive_number(
        exit_price, "Exit price"
    )

    if not trade_id:
        raise ValueError("Trade ID is required.")

    with transaction() as connection:
        trade = connection.execute(
            """
            SELECT *
            FROM trades
            WHERE trade_id = ?
            """,
            (trade_id,)
        ).fetchone()

        if trade is None:
            raise ValueError("Trade not found.")

        if trade["status"] != "OPEN":
            raise ValueError("Only open trades can be closed.")

        pnl = _calculate_trade_pnl(trade, exit_value)

        account = connection.execute(
            """
            SELECT balance
            FROM paper_accounts
            WHERE account_id = ?
            """,
            (trade["account_id"],)
        ).fetchone()

        if account is None:
            raise ValueError("Paper account not found.")

        new_balance = account["balance"] + pnl

        if new_balance < 0:
            raise ValueError(
                "Close rejected: result would make balance negative."
            )

        update_result = connection.execute(
            """
            UPDATE trades
            SET status = 'CLOSED',
                realized_pnl = ?,
                closed_at = CURRENT_TIMESTAMP
            WHERE trade_id = ?
              AND status = 'OPEN'
            """,
            (pnl, trade_id)
        )

        if update_result.rowcount != 1:
            raise ValueError(
                "Trade could not be closed. It may already be closed."
            )

        connection.execute(
            """
            UPDATE paper_accounts
            SET balance = ?
            WHERE account_id = ?
            """,
            (new_balance, trade["account_id"])
        )
        append_execution_event(
            connection, "POSITION_CLOSED", trade["account_id"],
            {
                "symbol": trade["symbol"],
                "side": trade["side"],
                "quantity": trade["quantity"],
                "entry_price": trade["entry_price"],
                "exit_price": exit_value,
                "gross_realized_pnl": pnl,
                "net_realized_pnl": pnl,
                "balance_after": new_balance,
                "status": "CLOSED",
                "mode": "paper_trading",
            },
            trade_id=trade_id,
            client_order_id=trade["client_order_id"],
            group_id=trade["position_group_id"],
        )

        if trade["position_group_id"]:
            remaining_group_trades = connection.execute(
                """
                SELECT COUNT(*) AS remaining
                FROM trades
                WHERE position_group_id = ?
                  AND status = 'OPEN'
                """,
                (trade["position_group_id"],)
            ).fetchone()["remaining"]

            if remaining_group_trades == 0:
                connection.execute(
                    """
                    UPDATE position_groups
                    SET status = 'CLOSED',
                        closed_at = CURRENT_TIMESTAMP
                    WHERE group_id = ?
                    """,
                    (trade["position_group_id"],)
                )

        remaining_open_risk = get_open_risk(
            connection, trade["account_id"]
        )

    return {
        "trade_id": trade_id,
        "symbol": trade["symbol"],
        "position_group_id": trade["position_group_id"],
        "status": "CLOSED",
        "exit_price": exit_value,
        "realized_pnl": round(pnl, 2),
        "new_balance": round(new_balance, 2),
        "remaining_open_risk": round(
            remaining_open_risk, 2
        ),
        "mode": "paper_trading"
    }


def close_position_group(group_id, exit_price):
    """Close every open position in a group atomically."""
    group_id = str(group_id).strip()

    exit_value = validate_positive_number(
        exit_price, "Exit price"
    )

    if not group_id:
        raise ValueError("Position group ID is required.")

    with transaction() as connection:
        group = connection.execute(
            """
            SELECT *
            FROM position_groups
            WHERE group_id = ?
            """,
            (group_id,)
        ).fetchone()

        if group is None:
            raise ValueError("Position group not found.")

        if group["status"] != "OPEN":
            raise ValueError("Position group is not open.")

        trades = connection.execute(
            """
            SELECT *
            FROM trades
            WHERE position_group_id = ?
              AND status = 'OPEN'
            """,
            (group_id,)
        ).fetchall()

        if not trades:
            raise ValueError(
                "Position group has no open positions."
            )

        account = connection.execute(
            """
            SELECT balance
            FROM paper_accounts
            WHERE account_id = ?
            """,
            (group["account_id"],)
        ).fetchone()

        if account is None:
            raise ValueError("Paper account not found.")

        total_pnl = sum(
            _calculate_trade_pnl(trade, exit_value)
            for trade in trades
        )

        new_balance = account["balance"] + total_pnl

        if new_balance < 0:
            raise ValueError(
                "Group close rejected: result would make "
                "balance negative."
            )

        closed_ids = []

        for trade in trades:
            pnl = _calculate_trade_pnl(trade, exit_value)

            result = connection.execute(
                """
                UPDATE trades
                SET status = 'CLOSED',
                    realized_pnl = ?,
                    closed_at = CURRENT_TIMESTAMP
                WHERE trade_id = ?
                  AND status = 'OPEN'
                """,
                (pnl, trade["trade_id"])
            )

            if result.rowcount != 1:
                raise ValueError(
                    "A group position could not be closed."
                )

            closed_ids.append(trade["trade_id"])

        connection.execute(
            """
            UPDATE paper_accounts
            SET balance = ?
            WHERE account_id = ?
            """,
            (new_balance, group["account_id"])
        )

        connection.execute(
            """
            UPDATE position_groups
            SET status = 'CLOSED',
                closed_at = CURRENT_TIMESTAMP
            WHERE group_id = ?
            """,
            (group_id,)
        )
        for trade in trades:
            pnl = _calculate_trade_pnl(trade, exit_value)
            append_execution_event(
                connection, "POSITION_CLOSED", group["account_id"],
                {
                    "symbol": trade["symbol"],
                    "side": trade["side"],
                    "quantity": trade["quantity"],
                    "entry_price": trade["entry_price"],
                    "exit_price": exit_value,
                    "gross_realized_pnl": pnl,
                    "net_realized_pnl": pnl,
                    "status": "CLOSED",
                    "mode": "paper_trading",
                },
                trade_id=trade["trade_id"],
                client_order_id=trade["client_order_id"],
                group_id=group_id,
            )
        append_execution_event(
            connection, "POSITION_GROUP_CLOSED", group["account_id"],
            {
                "symbol": group["symbol"],
                "side": group["side"],
                "closed_positions": len(closed_ids),
                "closed_trade_ids": closed_ids,
                "exit_price": exit_value,
                "gross_realized_pnl": total_pnl,
                "net_realized_pnl": total_pnl,
                "balance_after": new_balance,
                "status": "CLOSED",
                "mode": "paper_trading",
            },
            group_id=group_id,
        )

        remaining_open_risk = get_open_risk(
            connection, group["account_id"]
        )

    return {
        "group_id": group_id,
        "account_id": group["account_id"],
        "symbol": group["symbol"],
        "status": "CLOSED",
        "closed_positions": len(closed_ids),
        "closed_trade_ids": closed_ids,
        "exit_price": exit_value,
        "realized_pnl": round(total_pnl, 2),
        "new_balance": round(new_balance, 2),
        "remaining_open_risk": round(
            remaining_open_risk, 2
        ),
        "mode": "paper_trading"
    }


def create_copy_relationship(follower_account_id, source_account_id):
    """Create a follower-to-source relationship for paper trading."""
    follower_id = str(follower_account_id).strip()
    source_id = str(source_account_id).strip()

    if not follower_id or not source_id:
        raise ValueError("Follower and source account IDs are required.")

    if follower_id == source_id:
        raise ValueError("An account cannot follow itself.")

    relationship_id = str(uuid.uuid4())

    with transaction() as connection:
        accounts = connection.execute(
            """
            SELECT account_id
            FROM paper_accounts
            WHERE account_id IN (?, ?)
            """,
            (follower_id, source_id)
        ).fetchall()

        if len(accounts) != 2:
            raise ValueError("Source or follower paper account not found.")

        existing = connection.execute(
            """
            SELECT relationship_id
            FROM copy_relationships
            WHERE source_account_id = ?
              AND follower_account_id = ?
            """,
            (source_id, follower_id)
        ).fetchone()

        if existing:
            raise ValueError("Copy relationship already exists.")

        connection.execute(
            """
            INSERT INTO copy_relationships (
                relationship_id,
                source_account_id,
                follower_account_id,
                status
            )
            VALUES (?, ?, ?, 'ACTIVE')
            """,
            (relationship_id, source_id, follower_id)
        )

    return {
        "relationship_id": relationship_id,
        "source_account_id": source_id,
        "follower_account_id": follower_id,
        "status": "ACTIVE",
        "mode": "paper_trading"
    }


def get_copy_relationships(follower_account_id):
    """List copy relationships owned by a follower account."""
    follower_id = str(follower_account_id).strip()

    if not follower_id:
        raise ValueError("Follower account ID is required.")

    with get_connection() as connection:
        account = connection.execute(
            """
            SELECT account_id
            FROM paper_accounts
            WHERE account_id = ?
            """,
            (follower_id,)
        ).fetchone()

        if account is None:
            raise ValueError("Follower paper account not found.")

        rows = connection.execute(
            """
            SELECT
                relationship_id,
                source_account_id,
                follower_account_id,
                status,
                created_at,
                updated_at
            FROM copy_relationships
            WHERE follower_account_id = ?
            ORDER BY created_at DESC, relationship_id
            """,
            (follower_id,)
        ).fetchall()

    return {
        "follower_account_id": follower_id,
        "relationships": [dict(row) for row in rows],
        "count": len(rows),
        "mode": "paper_trading"
    }


def update_copy_relationship_status(relationship_id, new_status):
    """Pause, resume, or permanently stop a copy relationship."""
    relationship_id = str(relationship_id).strip()
    target = str(new_status).strip().upper()

    if not relationship_id:
        raise ValueError("Copy relationship ID is required.")

    if target not in ("ACTIVE", "PAUSED", "STOPPED"):
        raise ValueError("Invalid copy relationship status.")

    with transaction() as connection:
        relationship = connection.execute(
            """
            SELECT *
            FROM copy_relationships
            WHERE relationship_id = ?
            """,
            (relationship_id,)
        ).fetchone()

        if relationship is None:
            raise ValueError("Copy relationship not found.")

        current = relationship["status"]

        if current == "STOPPED":
            raise ValueError("A stopped copy relationship cannot be changed.")

        if current == target:
            raise ValueError("Copy relationship is already in that status.")

        connection.execute(
            """
            UPDATE copy_relationships
            SET status = ?, updated_at = CURRENT_TIMESTAMP
            WHERE relationship_id = ?
            """,
            (target, relationship_id)
        )

    return {
        "relationship_id": relationship_id,
        "source_account_id": relationship["source_account_id"],
        "follower_account_id": relationship["follower_account_id"],
        "previous_status": current,
        "status": target,
        "mode": "paper_trading"
    }

