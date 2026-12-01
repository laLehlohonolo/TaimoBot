"""Append-only administrator decision ledger for monthly CFTC BPR PDF reviews.

Review decisions document an administrator's disposition only. They never
release an artifact or authorize parsing, analysis, backtesting or execution.
"""
from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4


class BPRPDFReviewDecision(str, Enum):
    ACKNOWLEDGED = "ACKNOWLEDGED"
    REJECTED = "REJECTED"
    SOURCE_CORRECTION_REQUIRED = "SOURCE_CORRECTION_REQUIRED"
    ESCALATED = "ESCALATED"


def init_bpr_pdf_review_decisions(connection):
    """Create the append-only decision ledger and its database guards."""
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS bpr_pdf_review_decisions (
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
                REFERENCES bpr_pdf_artifact_versions(artifact_id),
            FOREIGN KEY (actor_user_id)
                REFERENCES users(user_id)
        );

        CREATE INDEX IF NOT EXISTS idx_bpr_pdf_review_decisions_artifact
            ON bpr_pdf_review_decisions(artifact_id, created_at, decision_id);

        CREATE TRIGGER IF NOT EXISTS bpr_pdf_review_decisions_no_update
        BEFORE UPDATE ON bpr_pdf_review_decisions
        BEGIN
            SELECT RAISE(ABORT, 'BPR PDF review decisions are append-only');
        END;

        CREATE TRIGGER IF NOT EXISTS bpr_pdf_review_decisions_no_delete
        BEFORE DELETE ON bpr_pdf_review_decisions
        BEGIN
            SELECT RAISE(ABORT, 'BPR PDF review decisions are append-only');
        END;
        """
    )


def append_bpr_pdf_review_decision(
    connection, *, artifact_id, actor_user_id, actor_email, decision, rationale
):
    """Append an admin disposition without changing artifact status or eligibility."""
    normalized = decision.value if isinstance(decision, BPRPDFReviewDecision) else str(decision)
    if normalized not in {item.value for item in BPRPDFReviewDecision}:
        raise ValueError("Unsupported BPR PDF review decision.")
    if not isinstance(rationale, str) or len(rationale.strip()) < 10:
        raise ValueError("A review rationale of at least 10 characters is required.")

    artifact = connection.execute(
        "SELECT artifact_id FROM bpr_pdf_artifact_versions WHERE artifact_id = ?",
        (artifact_id,),
    ).fetchone()
    if artifact is None:
        raise LookupError("BPR PDF artifact not found.")

    decision_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    normalized_email = actor_email.strip().lower()
    normalized_rationale = rationale.strip()
    connection.execute(
        """
        INSERT INTO bpr_pdf_review_decisions (
            decision_id, artifact_id, actor_user_id, actor_email,
            decision, rationale, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            decision_id, artifact_id, actor_user_id, normalized_email,
            normalized, normalized_rationale, created_at,
        ),
    )
    return {
        "decision_id": decision_id,
        "artifact_id": artifact_id,
        "actor_user_id": actor_user_id,
        "actor_email": normalized_email,
        "decision": normalized,
        "rationale": normalized_rationale,
        "created_at": created_at,
        "analysis_eligible": False,
        "backtest_eligible": False,
        "execution_eligible": False,
        "release_authorized": False,
    }
