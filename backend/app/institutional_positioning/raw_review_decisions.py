"""Append-only administrative disposition ledger for raw COT artifact reviews.

Decisions document review only. They never release quarantine or authorize analysis,
backtesting, strategy use, or execution.
"""
from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4


class RawCotReviewDecision(str, Enum):
    ACKNOWLEDGED = "ACKNOWLEDGED"
    REJECTED = "REJECTED"
    SOURCE_CORRECTION_REQUIRED = "SOURCE_CORRECTION_REQUIRED"
    ESCALATED = "ESCALATED"


def init_raw_cot_review_decisions(connection):
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS raw_cot_review_decisions (
            decision_id TEXT PRIMARY KEY,
            artifact_id TEXT NOT NULL,
            actor_user_id TEXT NOT NULL,
            actor_email TEXT NOT NULL,
            decision TEXT NOT NULL CHECK (
                decision IN (
                    'ACKNOWLEDGED',
                    'REJECTED',
                    'SOURCE_CORRECTION_REQUIRED',
                    'ESCALATED'
                )
            ),
            rationale TEXT NOT NULL CHECK (length(rationale) >= 10),
            created_at TEXT NOT NULL,
            FOREIGN KEY (artifact_id)
                REFERENCES raw_cot_artifact_versions(artifact_id),
            FOREIGN KEY (actor_user_id)
                REFERENCES users(user_id)
        );

        CREATE INDEX IF NOT EXISTS idx_raw_cot_review_decisions_artifact
            ON raw_cot_review_decisions(artifact_id, created_at, decision_id);

        CREATE TRIGGER IF NOT EXISTS raw_cot_review_decisions_no_update
        BEFORE UPDATE ON raw_cot_review_decisions
        BEGIN
            SELECT RAISE(ABORT, 'raw COT review decisions are append-only');
        END;

        CREATE TRIGGER IF NOT EXISTS raw_cot_review_decisions_no_delete
        BEFORE DELETE ON raw_cot_review_decisions
        BEGIN
            SELECT RAISE(ABORT, 'raw COT review decisions are append-only');
        END;
        """
    )


def append_raw_cot_review_decision(
    connection, *, artifact_id, actor_user_id, actor_email, decision, rationale
):
    """Append a review disposition; never mutate artifact status or eligibility."""
    normalized_decision = (
        decision.value if isinstance(decision, RawCotReviewDecision) else str(decision)
    )
    if normalized_decision not in {item.value for item in RawCotReviewDecision}:
        raise ValueError("Unsupported raw COT review decision.")
    if not isinstance(rationale, str) or len(rationale.strip()) < 10:
        raise ValueError("A review rationale of at least 10 characters is required.")

    artifact = connection.execute(
        "SELECT artifact_id FROM raw_cot_artifact_versions WHERE artifact_id = ?",
        (artifact_id,),
    ).fetchone()
    if artifact is None:
        raise LookupError("Raw COT artifact not found.")

    decision_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        INSERT INTO raw_cot_review_decisions (
            decision_id, artifact_id, actor_user_id, actor_email,
            decision, rationale, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            decision_id, artifact_id, actor_user_id, actor_email.strip().lower(),
            normalized_decision, rationale.strip(), created_at,
        ),
    )
    return {
        "decision_id": decision_id,
        "artifact_id": artifact_id,
        "actor_user_id": actor_user_id,
        "actor_email": actor_email.strip().lower(),
        "decision": normalized_decision,
        "rationale": rationale.strip(),
        "created_at": created_at,
        "analysis_eligible": False,
        "backtest_eligible": False,
        "execution_eligible": False,
    }
