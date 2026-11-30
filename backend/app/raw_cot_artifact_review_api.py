"""Admin-only, read-only review endpoints for quarantined raw COT artifacts.

The API exposes provenance, intake decisions, revision metadata and audit events.
It deliberately never returns original payload bytes or parses source contents.
"""
import json

from fastapi import APIRouter, Depends, HTTPException, Query

from .auth_routes import current_user, require_admin
from .database import get_connection

router = APIRouter()


def _decode_json(value, fallback):
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


@router.get("/admin/brain/raw-cot-artifacts")
def list_raw_cot_artifacts(
    status: str | None = Query(default=None, pattern=r"^(ACCEPTED_FOR_QUARANTINED_STORAGE|QUARANTINED)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user=Depends(current_user),
):
    """List artifact metadata only; never return raw source bytes."""
    require_admin(user)
    where = "WHERE intake_status = ?" if status else ""
    params = (status, limit, offset) if status else (limit, offset)
    with get_connection() as connection:
        total = connection.execute(
            f"SELECT COUNT(*) AS total FROM raw_cot_artifact_versions {where}",
            (status,) if status else (),
        ).fetchone()["total"]
        rows = connection.execute(
            f"""
            SELECT artifact_id, source_id, dataset_id, report_family,
                   report_date, revision_number, published_at, retrieved_at,
                   source_updated_at, schema_version, source_uri, license_notes,
                   declared_sha256, computed_sha256, intake_status,
                   quarantine_reasons_json, created_at
            FROM raw_cot_artifact_versions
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


@router.get("/admin/brain/raw-cot-artifacts/{artifact_id}")
def get_raw_cot_artifact_review(artifact_id: str, user=Depends(current_user)):
    """Inspect one artifact's metadata, revisions and intake events without bytes."""
    require_admin(user)
    with get_connection() as connection:
        artifact = connection.execute(
            """
            SELECT artifact_id, source_id, dataset_id, report_family,
                   report_date, revision_number, published_at, retrieved_at,
                   source_updated_at, schema_version, source_uri, license_notes,
                   declared_sha256, computed_sha256, intake_status,
                   quarantine_reasons_json, created_at
            FROM raw_cot_artifact_versions
            WHERE artifact_id = ?
            """,
            (artifact_id,),
        ).fetchone()
        if artifact is None:
            raise HTTPException(status_code=404, detail="Raw COT artifact not found.")
        identity = (
            artifact["source_id"], artifact["dataset_id"],
            artifact["report_family"], artifact["report_date"],
        )
        revisions = connection.execute(
            """
            SELECT artifact_id, revision_number, computed_sha256, intake_status,
                   published_at, retrieved_at, source_updated_at, created_at
            FROM raw_cot_artifact_versions
            WHERE source_id = ? AND dataset_id = ? AND report_family = ?
              AND report_date = ?
            ORDER BY revision_number ASC
            """,
            identity,
        ).fetchall()
        events = connection.execute(
            """
            SELECT event_id, request_fingerprint, disposition, intake_status,
                   reasons_json, envelope_json, received_at
            FROM raw_cot_intake_events
            WHERE artifact_id = ?
            ORDER BY received_at ASC, event_id ASC
            """,
            (artifact_id,),
        ).fetchall()

    return {
        "artifact": {
            **dict(artifact),
            "quarantine_reasons": _decode_json(artifact["quarantine_reasons_json"], []),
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
        "analysis_eligible": False,
        "backtest_eligible": False,
        "execution_eligible": False,
        "payload_included": False,
    }
