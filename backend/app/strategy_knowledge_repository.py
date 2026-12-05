"""SQLAlchemy Core proof-of-concept repository for strategy knowledge.

Not wired into FastAPI: the existing SQLite runtime remains authoritative.
The users table declaration captures only the referenced identity key needed
by this isolated repository proof of concept; it is not a full users schema.
"""
from __future__ import annotations

import uuid

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    MetaData,
    String,
    Table,
    Text,
    and_,
    func,
    or_,
    select,
)

metadata = MetaData()

# Minimal referenced-key declaration for this isolated repository mapping.
users = Table(
    "users",
    metadata,
    Column("user_id", String(80), primary_key=True),
)

strategy_knowledge = Table(
    "strategy_knowledge",
    metadata,
    Column("strategy_id", String(80), primary_key=True),
    Column(
        "owner_user_id",
        String(80),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=True,
    ),
    Column("name", String(160), nullable=False),
    Column("category", String(60), nullable=False),
    Column("description", Text, nullable=False),
    Column("entry_logic", Text, nullable=False),
    Column("exit_logic", Text, nullable=False),
    Column("risk_notes", Text, nullable=False),
    Column("provenance", String(40), nullable=False),
    Column("evidence_status", String(40), nullable=False),
    Column(
        "created_at",
        String(40),
        nullable=False,
        server_default=func.current_timestamp(),
    ),
    Column(
        "updated_at",
        String(40),
        nullable=False,
        server_default=func.current_timestamp(),
    ),
    CheckConstraint(
        "evidence_status IN "
        "('UNVALIDATED', 'BACKTESTED', 'PAPER_TESTED', 'VALIDATED', 'RETIRED')",
        name="ck_strategy_knowledge_evidence_status",
    ),
)

Index(
    "idx_strategy_knowledge_owner",
    strategy_knowledge.c.owner_user_id,
    strategy_knowledge.c.created_at,
)
Index(
    "idx_strategy_knowledge_category",
    strategy_knowledge.c.category,
    strategy_knowledge.c.evidence_status,
)

_FIELDS = (
    "strategy_id",
    "owner_user_id",
    "name",
    "category",
    "description",
    "entry_logic",
    "exit_logic",
    "risk_notes",
    "provenance",
    "evidence_status",
    "created_at",
    "updated_at",
)


def _as_dict(row):
    return {field: row._mapping[field] for field in _FIELDS}


class StrategyKnowledgeRepository:
    """Portable repository; caller owns engine lifecycle."""

    def __init__(self, engine):
        self.engine = engine

    def create_schema_for_tests(self):
        """Create the isolated identity key and repository tables for tests."""
        metadata.create_all(self.engine)

    def list_for_user(self, user_id):
        statement = (
            select(*(strategy_knowledge.c[field] for field in _FIELDS))
            .where(
                or_(
                    strategy_knowledge.c.owner_user_id.is_(None),
                    strategy_knowledge.c.owner_user_id == user_id,
                )
            )
            .order_by(
                strategy_knowledge.c.owner_user_id.is_not(None),
                strategy_knowledge.c.category,
                strategy_knowledge.c.name,
            )
        )
        with self.engine.connect() as connection:
            rows = connection.execute(statement).fetchall()
        return {"count": len(rows), "strategies": [_as_dict(row) for row in rows]}

    def create_for_user(self, user_id, payload):
        strategy_id = "strat_" + uuid.uuid4().hex
        values = {
            "strategy_id": strategy_id,
            "owner_user_id": user_id,
            "name": payload["name"],
            "category": payload["category"],
            "description": payload["description"],
            "entry_logic": payload["entry_logic"],
            "exit_logic": payload["exit_logic"],
            "risk_notes": payload["risk_notes"],
            "provenance": "USER_SUBMITTED",
            "evidence_status": "UNVALIDATED",
        }
        with self.engine.begin() as connection:
            connection.execute(strategy_knowledge.insert().values(**values))
            row = connection.execute(
                select(*(strategy_knowledge.c[field] for field in _FIELDS)).where(
                    strategy_knowledge.c.strategy_id == strategy_id
                )
            ).one()
        return _as_dict(row)

    def get_for_user(self, strategy_id, user_id):
        statement = select(
            *(strategy_knowledge.c[field] for field in _FIELDS)
        ).where(
            and_(
                strategy_knowledge.c.strategy_id == strategy_id,
                or_(
                    strategy_knowledge.c.owner_user_id.is_(None),
                    strategy_knowledge.c.owner_user_id == user_id,
                ),
            )
        )
        with self.engine.connect() as connection:
            row = connection.execute(statement).first()
        return _as_dict(row) if row is not None else None
