"""Admin-only append/read endpoints for the BPR PDF review decision ledger."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth_routes import current_user, require_admin
from ..database import get_connection
from .bpr_pdf_review_decisions import (
    BPRPDFReviewDecision,
    append_bpr_pdf_review_decision,
)

router = APIRouter()


class BPRPDFReviewDecisionRequest(BaseModel):
    decision: BPRPDFReviewDecision
    rationale: str = Field(min_length=10, max_length=2000)


@router.post(
    "/admin/brain/bpr-pdf-artifacts/{artifact_id}/review-decisions",
    status_code=201,
)
def append_bpr_pdf_review_decision_route(
    artifact_id: str,
    request: BPRPDFReviewDecisionRequest,
    user=Depends(current_user),
):
    """Append an admin review disposition; never release or authorize the PDF."""
    require_admin(user)
    try:
        with get_connection() as connection:
            return append_bpr_pdf_review_decision(
                connection,
                artifact_id=artifact_id,
                actor_user_id=user["user_id"],
                actor_email=user["email"],
                decision=request.decision,
                rationale=request.rationale,
            )
    except LookupError:
        raise HTTPException(status_code=404, detail="BPR PDF artifact not found.")


@router.get(
    "/admin/brain/bpr-pdf-artifacts/{artifact_id}/review-decisions"
)
def list_bpr_pdf_review_decisions(artifact_id: str, user=Depends(current_user)):
    """Return immutable administrator review history for one BPR PDF artifact."""
    require_admin(user)
    with get_connection() as connection:
        artifact = connection.execute(
            "SELECT artifact_id FROM bpr_pdf_artifact_versions WHERE artifact_id = ?",
            (artifact_id,),
        ).fetchone()
        if artifact is None:
            raise HTTPException(status_code=404, detail="BPR PDF artifact not found.")
        rows = connection.execute(
            """
            SELECT decision_id, artifact_id, actor_user_id, actor_email,
                   decision, rationale, created_at
            FROM bpr_pdf_review_decisions
            WHERE artifact_id = ?
            ORDER BY created_at ASC, decision_id ASC
            """,
            (artifact_id,),
        ).fetchall()
    return {
        "artifact_id": artifact_id,
        "decisions": [
            {
                **dict(row),
                "analysis_eligible": False,
                "backtest_eligible": False,
                "execution_eligible": False,
                "release_authorized": False,
            }
            for row in rows
        ],
        "review_only": True,
    }
