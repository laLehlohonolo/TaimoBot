"""Admin-only append/read endpoints for the BPR PDF review decision ledger."""
import base64
import json

from fastapi import APIRouter, Depends, HTTPException, Query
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


def _encode_review_cursor(artifact_id, after, upper):
    payload = json.dumps(
        {
            "version": 1,
            "artifact_id": artifact_id,
            "after": list(after),
            "upper": list(upper),
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_review_cursor(token, expected_artifact_id):
    try:
        if not isinstance(token, str) or not token or len(token) > 2048:
            raise ValueError("Invalid cursor length.")
        padded = token + "=" * (-len(token) % 4)
        payload = json.loads(base64.b64decode(
            padded.encode("ascii"), altchars=b"-_", validate=True
        ))
        if (
            not isinstance(payload, dict)
            or set(payload) != {"version", "artifact_id", "after", "upper"}
            or type(payload["version"]) is not int
            or payload["version"] != 1
            or payload["artifact_id"] != expected_artifact_id
        ):
            raise ValueError("Cursor schema or artifact binding is invalid.")
        after = payload["after"]
        upper = payload["upper"]
        if (
            not isinstance(after, list) or len(after) != 2
            or not all(isinstance(item, str) and item for item in after)
            or not isinstance(upper, list) or len(upper) != 2
            or not all(isinstance(item, str) and item for item in upper)
            or tuple(after) > tuple(upper)
        ):
            raise ValueError("Invalid cursor fields.")
        return tuple(after), tuple(upper)
    except (ValueError, TypeError, KeyError, UnicodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Invalid review-history cursor.") from exc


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
def list_bpr_pdf_review_decisions(
    artifact_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    cursor: str | None = Query(default=None, max_length=2048),
    user=Depends(current_user),
):
    """Return a bounded page; cursors pin traversal to the first-page high-water mark."""
    require_admin(user)
    if cursor is not None and offset != 0:
        raise HTTPException(status_code=422, detail="Cursor and offset cannot be combined.")

    with get_connection() as connection:
        artifact = connection.execute(
            "SELECT artifact_id FROM bpr_pdf_artifact_versions WHERE artifact_id = ?",
            (artifact_id,),
        ).fetchone()
        if artifact is None:
            raise HTTPException(status_code=404, detail="BPR PDF artifact not found.")

        if cursor is None:
            high = connection.execute(
                """
                SELECT created_at, decision_id
                FROM bpr_pdf_review_decisions
                WHERE artifact_id = ?
                ORDER BY created_at DESC, decision_id DESC
                LIMIT 1
                """,
                (artifact_id,),
            ).fetchone()
            upper = (high["created_at"], high["decision_id"]) if high else None
            after = None
        else:
            after, upper = _decode_review_cursor(cursor, artifact_id)

        if upper is None:
            total = 0
            rows = []
        else:
            total = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM bpr_pdf_review_decisions
                WHERE artifact_id = ?
                  AND (created_at, decision_id) <= (?, ?)
                """,
                (artifact_id, upper[0], upper[1]),
            ).fetchone()["total"]

            if after is None:
                rows = connection.execute(
                    """
                    SELECT decision_id, artifact_id, actor_user_id, actor_email,
                           decision, rationale, created_at
                    FROM bpr_pdf_review_decisions
                    WHERE artifact_id = ?
                      AND (created_at, decision_id) <= (?, ?)
                    ORDER BY created_at ASC, decision_id ASC
                    LIMIT ? OFFSET ?
                    """,
                    (artifact_id, upper[0], upper[1], limit + 1, offset),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT decision_id, artifact_id, actor_user_id, actor_email,
                           decision, rationale, created_at
                    FROM bpr_pdf_review_decisions
                    WHERE artifact_id = ?
                      AND (created_at, decision_id) > (?, ?)
                      AND (created_at, decision_id) <= (?, ?)
                    ORDER BY created_at ASC, decision_id ASC
                    LIMIT ?
                    """,
                    (artifact_id, after[0], after[1], upper[0], upper[1], limit + 1),
                ).fetchall()

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = None
    if has_more and page_rows:
        last = page_rows[-1]
        next_cursor = _encode_review_cursor(
            artifact_id, (last["created_at"], last["decision_id"]), upper
        )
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
            for row in page_rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
        "next_cursor": next_cursor,
        "review_only": True,
        "payloads_included": False,
    }
