"""Declarative SQLAlchemy Core metadata for the captured TaimoBot schema.

This is a portability mapping only. It is deliberately not wired into FastAPI
startup and must not be used to create or migrate an existing database yet.
"""
from sqlalchemy import (
    CheckConstraint, Column, Float, ForeignKey, Index, Integer, MetaData,
    String, Table, Text, UniqueConstraint, text,
)

metadata = MetaData()

users = Table(
    "users", metadata,
    Column("user_id", Text, primary_key=True),
    Column("email", String(collation="NOCASE"), nullable=False, unique=True),
    Column("password_hash", Text, nullable=False),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
)

participant_milestones = Table(
    "participant_milestones", metadata,
    Column("user_id", Text, ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True),
    Column("joined_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    Column("first_trade_at", Text),
)

auth_login_attempts = Table(
    "auth_login_attempts", metadata,
    Column("email", Text, primary_key=True),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    Column("window_started_at", Text, nullable=False),
    Column("locked_until", Text),
)

auth_sessions = Table(
    "auth_sessions", metadata,
    Column("token_hash", Text, primary_key=True),
    Column("user_id", Text, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
    Column("expires_at", Text, nullable=False),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
)
Index("idx_auth_sessions_user", auth_sessions.c.user_id)

paper_accounts = Table(
    "paper_accounts", metadata,
    Column("account_id", Text, primary_key=True),
    Column("owner_user_id", Text, ForeignKey("users.user_id")),
    Column("starting_balance", Float, nullable=False),
    Column("balance", Float, nullable=False),
    Column("risk_profile", Text),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    CheckConstraint("starting_balance > 0", name="ck_paper_accounts_starting_balance_positive"),
    CheckConstraint("balance >= 0", name="ck_paper_accounts_balance_nonnegative"),
)

trades = Table(
    "trades", metadata,
    Column("trade_id", Text, primary_key=True),
    Column("account_id", Text, ForeignKey("paper_accounts.account_id"), nullable=False),
    Column("client_order_id", Text, nullable=False, unique=True),
    Column("symbol", Text, nullable=False),
    Column("side", Text, nullable=False),
    Column("quantity", Float, nullable=False),
    Column("entry_price", Float, nullable=False),
    Column("stop_loss", Float, nullable=False),
    Column("take_profit", Float),
    Column("status", Text, nullable=False, server_default=text("'PENDING'")),
    Column("risk_amount", Float, nullable=False),
    Column("realized_pnl", Float, nullable=False, server_default=text("0")),
    Column("opened_at", Text),
    Column("closed_at", Text),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    Column("position_group_id", Text),
    Column("copied_from_trade_id", Text),
    Column("copy_group_id", Text),
    Column("gross_realized_pnl", Float),
    Column("spread_cost", Float, nullable=False, server_default=text("0")),
    Column("commission_cost", Float, nullable=False, server_default=text("0")),
    Column("swap_cost", Float, nullable=False, server_default=text("0")),
    Column("other_costs", Float, nullable=False, server_default=text("0")),
    CheckConstraint("side IN ('BUY', 'SELL')", name="ck_trades_side"),
    CheckConstraint("quantity > 0", name="ck_trades_quantity_positive"),
    CheckConstraint("entry_price > 0", name="ck_trades_entry_price_positive"),
    CheckConstraint("stop_loss > 0", name="ck_trades_stop_loss_positive"),
    CheckConstraint("status IN ('PENDING','OPEN','CLOSED','REJECTED')", name="ck_trades_status"),
    CheckConstraint("risk_amount >= 0", name="ck_trades_risk_nonnegative"),
)
Index("idx_trades_account", trades.c.account_id)
Index("idx_trades_status", trades.c.status)
Index("idx_trades_position_group", trades.c.position_group_id)
Index("idx_trades_copy_group", trades.c.copy_group_id)

position_groups = Table(
    "position_groups", metadata,
    Column("group_id", Text, primary_key=True),
    Column("account_id", Text, ForeignKey("paper_accounts.account_id"), nullable=False),
    Column("symbol", Text, nullable=False),
    Column("side", Text, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'OPEN'")),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    Column("closed_at", Text),
    CheckConstraint("side IN ('BUY', 'SELL')", name="ck_position_groups_side"),
    CheckConstraint("status IN ('OPEN', 'CLOSED')", name="ck_position_groups_status"),
)
Index("idx_position_groups_account", position_groups.c.account_id)

copy_relationships = Table(
    "copy_relationships", metadata,
    Column("relationship_id", Text, primary_key=True),
    Column("source_account_id", Text, ForeignKey("paper_accounts.account_id"), nullable=False),
    Column("follower_account_id", Text, ForeignKey("paper_accounts.account_id"), nullable=False),
    Column("status", Text, nullable=False, server_default=text("'ACTIVE'")),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    Column("updated_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    CheckConstraint("source_account_id <> follower_account_id", name="ck_copy_relationships_distinct_accounts"),
    UniqueConstraint("source_account_id", "follower_account_id", name="uq_copy_relationships_accounts"),
    CheckConstraint("status IN ('ACTIVE', 'PAUSED', 'STOPPED')", name="ck_copy_relationships_status"),
)
Index("idx_copy_relationships_source", copy_relationships.c.source_account_id, copy_relationships.c.status)
Index("idx_copy_relationships_follower", copy_relationships.c.follower_account_id, copy_relationships.c.status)

copy_executions = Table(
    "copy_executions", metadata,
    Column("copy_execution_id", Text, primary_key=True),
    Column("relationship_id", Text, ForeignKey("copy_relationships.relationship_id"), nullable=False),
    Column("source_trade_id", Text, ForeignKey("trades.trade_id"), nullable=False),
    Column("copied_trade_id", Text, ForeignKey("trades.trade_id")),
    Column("status", Text, nullable=False, server_default=text("'PENDING'")),
    Column("failure_reason", Text),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    Column("updated_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    Column("lease_token", Text),
    Column("lease_expires_at", Text),
    UniqueConstraint("relationship_id", "source_trade_id", name="uq_copy_executions_relationship_source"),
    CheckConstraint("status IN ('PENDING', 'COPIED', 'FAILED', 'CLOSED')", name="ck_copy_executions_status"),
)
Index("idx_copy_executions_source_trade", copy_executions.c.source_trade_id)
Index("idx_copy_executions_copied_trade", copy_executions.c.copied_trade_id)

system_safety_state = Table(
    "system_safety_state", metadata,
    Column("singleton_id", Integer, primary_key=True),
    Column("emergency_stop_active", Integer, nullable=False, server_default=text("0")),
    Column("updated_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    CheckConstraint("singleton_id = 1", name="ck_system_safety_state_singleton"),
    CheckConstraint("emergency_stop_active IN (0, 1)", name="ck_system_safety_state_emergency_stop"),
)

strategy_knowledge = Table(
    "strategy_knowledge", metadata,
    Column("strategy_id", Text, primary_key=True),
    Column("owner_user_id", Text, ForeignKey("users.user_id", ondelete="CASCADE")),
    Column("name", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("description", Text, nullable=False),
    Column("entry_logic", Text, nullable=False),
    Column("exit_logic", Text, nullable=False),
    Column("risk_notes", Text, nullable=False),
    Column("provenance", Text, nullable=False, server_default=text("'USER_SUBMITTED'")),
    Column("evidence_status", Text, nullable=False, server_default=text("'UNVALIDATED'")),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    Column("updated_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    CheckConstraint("evidence_status IN ('UNVALIDATED','BACKTESTED','PAPER_TESTED','VALIDATED','RETIRED')", name="ck_strategy_knowledge_evidence_status"),
)
Index("idx_strategy_knowledge_owner", strategy_knowledge.c.owner_user_id, strategy_knowledge.c.created_at)
Index("idx_strategy_knowledge_category", strategy_knowledge.c.category, strategy_knowledge.c.evidence_status)

brain_session_calendars = Table(
    "brain_session_calendars", metadata,
    Column("calendar_id", Text, primary_key=True),
    Column("provider", Text, nullable=False),
    Column("symbol", Text, nullable=False),
    Column("version", Integer, nullable=False),
    Column("status", Text, nullable=False),
    Column("source_verified", Integer, nullable=False, server_default=text("0")),
    Column("admin_reviewed", Integer, nullable=False, server_default=text("0")),
    Column("submitted_by", Text, nullable=False),
    Column("reviewed_by", Text),
    Column("record_json", Text, nullable=False),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    CheckConstraint("version > 0", name="ck_brain_session_calendars_version_positive"),
    CheckConstraint("source_verified IN (0,1)", name="ck_brain_session_calendars_source_verified"),
    CheckConstraint("admin_reviewed IN (0,1)", name="ck_brain_session_calendars_admin_reviewed"),
    UniqueConstraint("provider", "symbol", "version", name="uq_brain_session_calendars_provider_symbol_version"),
)

brain_session_calendar_decisions = Table(
    "brain_session_calendar_decisions", metadata,
    Column("decision_id", Text, primary_key=True),
    Column("calendar_id", Text, ForeignKey("brain_session_calendars.calendar_id"), nullable=False),
    Column("actor_user_id", Text, nullable=False),
    Column("actor_email", Text, nullable=False),
    Column("decision", Text, nullable=False),
    Column("rationale", Text, nullable=False),
    Column("evidence_url", Text, nullable=False),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    CheckConstraint("decision IN ('VERIFY_SOURCE','APPROVE_CALENDAR','REJECT_CALENDAR')", name="ck_brain_session_calendar_decisions_decision"),
)

brain_session_calendar_audit = Table(
    "brain_session_calendar_audit", metadata,
    Column("audit_id", Text, primary_key=True),
    Column("calendar_id", Text, ForeignKey("brain_session_calendars.calendar_id"), nullable=False),
    Column("event_type", Text, nullable=False),
    Column("actor_user_id", Text, nullable=False),
    Column("details_json", Text, nullable=False),
    Column("created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
)

EXPECTED_TABLE_NAMES = frozenset({
    "users", "participant_milestones", "auth_login_attempts", "auth_sessions",
    "paper_accounts", "trades", "position_groups", "copy_relationships",
    "copy_executions", "system_safety_state", "strategy_knowledge",
    "brain_session_calendars", "brain_session_calendar_decisions",
    "brain_session_calendar_audit",
})
