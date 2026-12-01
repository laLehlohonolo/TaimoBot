"""Admin-only, read-only review routes for quarantined CFTC BPR PDF artifacts.

Only metadata, provenance, revisions and intake events are exposed. Original
PDF payload bytes are never returned and no document parsing is performed.
"""
import json

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth_routes import current_user, require_admin
from ..database import get_connection

router = APIRouter()


def _decode_json(value, fallback):
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


@router.get("/admin/brain/bpr-pdf-artifacts")
def list_bpr_pdf_artifacts(
    status: str | None = Query(
        default=None,
        pattern=r"^(ACCEPTED_FOR_QUARANTINE|QUARANTINED)$",
    ),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user=Depends(current_user),
):
    """List BPR PDF artifact metadata only; never return original bytes."""
    require_admin(user)
    where = "WHERE intake_status = ?" if status else ""
    params = (status, limit, offset) if status else (limit, offset)
    with get_connection() as connection:
        total = connection.execute(
            f"SELECT COUNT(*) AS total FROM bpr_pdf_artifact_versions {where}",
            (status,) if status else (),
        ).fetchone()["total"]
        rows = connection.execute(
            f"""
            SELECT artifact_id, source_id, dataset_id, report_date,
                   revision_number, published_at, retrieved_at, source_uri,
                   license_notes, filename, declared_sha256, computed_sha256,
                   byte_count, intake_status, quarantine_reasons_json, created_at
            FROM bpr_pdf_artifact_versions
            {where}
            ORDER BY created_at DESC, artifact_id ASC
            LIMIT ? OFFSET ?
            """,
            params,
        ).fetchall()

    return {
        "artifacts": [
            {
                **dict(row),
                "quarantine_reasons": _decode_json(row["quarantine_reasons_json"], []),
                "analysis_eligible": False,
                "backtest_eligible": False,
                "execution_eligible": False,
            }
            for row in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
        "payloads_included": False,
    }


@router.get("/admin/brain/bpr-pdf-artifacts/{artifact_id}")
def get_bpr_pdf_artifact_review(artifact_id: str, user=Depends(current_user)):
    """Inspect one artifact's metadata, source revisions and audit events."""
    require_admin(user)
    with get_connection() as connection:
        artifact = connection.execute(
            """
            SELECT artifact_id, source_id, dataset_id, report_date,
                   revision_number, published_at, retrieved_at, source_uri,
                   license_notes, filename, declared_sha256, computed_sha256,
                   byte_count, intake_status, quarantine_reasons_json, created_at
            FROM bpr_pdf_artifact_versions
            WHERE artifact_id = ?
            """,
            (artifact_id,),
        ).fetchone()
        if artifact is None:
            raise HTTPException(status_code=404, detail="BPR PDF artifact not found.")

        identity = (
            artifact["source_id"], artifact["dataset_id"], artifact["report_date"],
        )
        revisions = connection.execute(
            """
            SELECT artifact_id, revision_number, computed_sha256, intake_status,
                   byte_count, published_at, retrieved_at, created_at
            FROM bpr_pdf_artifact_versions
            WHERE source_id = ? AND dataset_id = ? AND report_date = ?
            ORDER BY revision_number ASC
            """,
            identity,
        ).fetchall()
        events = connection.execute(
            """
            SELECT event_id, request_fingerprint, disposition, intake_status,
                   reasons_json, envelope_json, received_at
            FROM bpr_pdf_intake_events
            WHERE artifact_id = ?
            ORDER BY received_at ASC, event_id ASC
            """,
            (artifact_id,),
        ).fetchall()

        review_decisions = connection.execute(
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
        "artifact": {
            **dict(artifact),
            "quarantine_reasons": _decode_json(
                artifact["quarantine_reasons_json"], []
            ),
        },
        "revisions": [dict(row) for row in revisions],
        "intake_events": [
            {
                **dict(row),
                "reasons": _decode_json(row["reasons_json"], []),
                "envelope": _decode_json(row["envelope_json"], {}),
            }
            for row in events
        ],
        "review_decisions": [
            {
                **dict(row),
                "analysis_eligible": False,
                "backtest_eligible": False,
                "execution_eligible": False,
                "release_authorized": False,
            }
            for row in review_decisions
        ],
        "review_only": True,
        "analysis_eligible": False,
        "backtest_eligible": False,
        "execution_eligible": False,
        "payload_included": False,
    }
