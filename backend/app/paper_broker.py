"""Broker-neutral paper execution adapter.

The first implementation is deliberately simulated and XAUUSD-only.
It delegates position sizing, the combined-risk reservation, persistence,
and emergency-stop checks to the existing execution service.
"""
from dataclasses import dataclass
import logging
from typing import Protocol
import uuid

from .execution import DEFAULT_SYMBOL, open_paper_trade, validate_symbol
from .risk import RiskError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PaperOrderIntent:
    account_id: str
    client_order_id: str
    symbol: str
    side: str
    entry_price: float
    stop_loss: float
    take_profit: float | None = None


class BrokerAdapter(Protocol):
    """Common contract for paper and future authorized broker adapters."""

    def place_order(self, intent: PaperOrderIntent) -> dict:
        """Submit an order and return its execution result."""


class SimulatedPaperBroker:
    """Execute paper orders without connecting to an external broker."""

    platform = "SIMULATED"
    supported_symbols = frozenset({DEFAULT_SYMBOL})

    def place_order(self, intent: PaperOrderIntent) -> dict:
        symbol = validate_symbol(intent.symbol)
        if symbol not in self.supported_symbols:
            raise ValueError(
                f"Simulated paper broker currently supports "
                f"{DEFAULT_SYMBOL} only."
            )

        intent_id = str(uuid.uuid4())
        logger.info(
            "paper_trade_intent_received",
            extra={
                "intent_id": intent_id,
                "account_id": intent.account_id,
                "client_order_id": intent.client_order_id,
                "symbol": symbol,
                "side": intent.side,
            },
        )

        try:
            # Existing execution service performs the authoritative risk
            # calculation and atomically reserves risk with position creation.
            position = open_paper_trade(
                account_id=intent.account_id,
                client_order_id=intent.client_order_id,
                side=intent.side,
                entry_price=intent.entry_price,
                stop_loss=intent.stop_loss,
                take_profit=intent.take_profit,
                symbol=symbol,
            )
        except (RiskError, ValueError):
            logger.warning(
                "paper_trade_risk_or_execution_rejected",
                extra={
                    "intent_id": intent_id,
                    "client_order_id": intent.client_order_id,
                    "symbol": symbol,
                },
            )
            raise

        fill_id = str(uuid.uuid4())
        result = {
            "intent_id": intent_id,
            "order_id": intent.client_order_id,
            "fill_id": fill_id,
            "platform": self.platform,
            "order_status": "FILLED",
            "fill_price": position["entry_price"],
            "position": position,
            "mode": "paper_trading",
            "external_broker_connected": False,
        }
        logger.info(
            "paper_order_filled",
            extra={
                "intent_id": intent_id,
                "order_id": intent.client_order_id,
                "fill_id": fill_id,
                "trade_id": position["trade_id"],
                "fill_price": position["entry_price"],
                "risk_amount": position["risk_amount"],
                "total_open_risk": position["total_open_risk"],
            },
        )
        return result
