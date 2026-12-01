"""Append-only SQLite storage for original monthly CFTC BPR PDF artifacts.

Only original bytes and intake provenance are stored. This module never parses,
renders, extracts, OCRs, interprets, or authorizes analysis or trading.
"""
from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import json
import sqlite3
import uuid

from app.institutional_positioning.bpr_pdf_intake import (
    BPRPDFArtifactSubmission,
    BPRPDFIntakeDecision,
    assess_bpr_pdf_artifact,
)


class BPRPDFStoreDisposition(str):
    STORED_NEW = "STORED_NEW"
    DUPLICATE = "DUPLICATE"
    NEW_SOURCE_REVISION = "NEW_SOURCE_REVISION"


@dataclass(frozen=True)
class BPRPDFStoreResult:
    artifact_id: str
    disposition: str
    revision_number: int
    intake_decision: BPRPDFIntakeDecision


def init_bpr_pdf_artifact_store(connection):
    """Create immutable BPR PDF version and intake-event tables."""
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS bpr_pdf_artifact_versions (
            artifact_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            dataset_id TEXT NOT NULL,
            report_date TEXT NOT NULL,
            revision_number INTEGER NOT NULL CHECK (revision_number > 0),
            published_at TEXT NOT NULL,
            retrieved_at TEXT NOT NULL,
            source_uri TEXT NOT NULL,
            license_notes TEXT NOT NULL,
            filename TEXT NOT NULL,
            declared_sha256 TEXT NOT NULL,
            computed_sha256 TEXT NOT NULL,
            byte_count INTEGER NOT NULL CHECK (byte_count >= 0),
            payload BLOB NOT NULL,
            intake_status TEXT NOT NULL CHECK (
                intake_status IN ('ACCEPTED_FOR_QUARANTINE', 'QUARANTINED')
            ),
            quarantine_reasons_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (source_id, dataset_id, report_date, computed_sha256),
            UNIQUE (source_id, dataset_id, report_date, revision_number)
        );

        CREATE INDEX IF NOT EXISTS idx_bpr_pdf_versions_report
            ON bpr_pdf_artifact_versions(source_id, dataset_id, report_date);

        CREATE TABLE IF NOT EXISTS bpr_pdf_intake_events (
            event_id TEXT PRIMARY KEY,
            artifact_id TEXT NOT NULL,
            request_fingerprint TEXT NOT NULL UNIQUE,
            disposition TEXT NOT NULL CHECK (
                disposition IN ('STORED_NEW', 'DUPLICATE', 'NEW_SOURCE_REVISION')
            ),
            intake_status TEXT NOT NULL CHECK (
                intake_status IN ('ACCEPTED_FOR_QUARANTINE', 'QUARANTINED')
            ),
            reasons_json TEXT NOT NULL,
            envelope_json TEXT NOT NULL,
            received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (artifact_id)
                REFERENCES bpr_pdf_artifact_versions(artifact_id)
        );

        CREATE INDEX IF NOT EXISTS idx_bpr_pdf_events_artifact
            ON bpr_pdf_intake_events(artifact_id, received_at);

        CREATE TRIGGER IF NOT EXISTS bpr_pdf_versions_no_update
        BEFORE UPDATE ON bpr_pdf_artifact_versions
        BEGIN
            SELECT RAISE(ABORT, 'BPR PDF artifact versions are append-only');
        END;

        CREATE TRIGGER IF NOT EXISTS bpr_pdf_versions_no_delete
        BEFORE DELETE ON bpr_pdf_artifact_versions
        BEGIN
            SELECT RAISE(ABORT, 'BPR PDF artifact versions are append-only');
        END;

        CREATE TRIGGER IF NOT EXISTS bpr_pdf_events_no_update
        BEFORE UPDATE ON bpr_pdf_intake_events
        BEGIN
            SELECT RAISE(ABORT, 'BPR PDF intake events are append-only');
        END;

        CREATE TRIGGER IF NOT EXISTS bpr_pdf_events_no_delete
        BEFORE DELETE ON bpr_pdf_intake_events
        BEGIN
            SELECT RAISE(ABORT, 'BPR PDF intake events are append-only');
        END;
        """
    )


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _envelope(submission):
    return {
        "source_id": submission.source_id,
        "dataset_id": submission.dataset_id,
        "report_date": _iso(submission.report_date),
        "published_at": _iso(submission.published_at),
        "retrieved_at": _iso(submission.retrieved_at),
        "source_uri": submission.source_uri,
        "license_notes": submission.license_notes,
        "filename": submission.filename,
        "declared_sha256": submission.declared_sha256,
    }


def store_bpr_pdf_artifact(connection, submission: BPRPDFArtifactSubmission):
    """Store exact PDF bytes idempotently and append a provenance event.

    Same source/report/content resolves to one immutable artifact. Changed bytes
    create a new revision. A distinct envelope retry is audited once. Invalid
    byte payload types are rejected because they cannot be safely preserved.
    """
    if not isinstance(submission.payload, bytes):
        raise ValueError("BPR PDF storage requires original payload bytes.")

    decision = assess_bpr_pdf_artifact(submission)
    computed_sha256 = hashlib.sha256(submission.payload).hexdigest()
    report_date = _iso(submission.report_date)
    envelope = _envelope(submission)
    envelope_json = json.dumps(envelope, sort_keys=True, separators=(",", ":"))
    reasons = [reason.value for reason in decision.reasons]
    fingerprint_source = {
        "envelope": envelope,
        "computed_sha256": computed_sha256,
        "intake_status": decision.status.value,
        "reasons": reasons,
    }
    fingerprint = hashlib.sha256(
        json.dumps(fingerprint_source, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    identity = (submission.source_id, submission.dataset_id, report_date)

    connection.execute("SAVEPOINT bpr_pdf_store")
    try:
        previous_event = connection.execute(
            "SELECT artifact_id FROM bpr_pdf_intake_events WHERE request_fingerprint = ?",
            (fingerprint,),
        ).fetchone()
        if previous_event is not None:
            row = connection.execute(
                "SELECT revision_number FROM bpr_pdf_artifact_versions WHERE artifact_id = ?",
                (previous_event["artifact_id"],),
            ).fetchone()
            connection.execute("RELEASE SAVEPOINT bpr_pdf_store")
            return BPRPDFStoreResult(
                previous_event["artifact_id"], BPRPDFStoreDisposition.DUPLICATE,
                row["revision_number"], decision,
            )

        existing = connection.execute(
            """
            SELECT artifact_id, revision_number FROM bpr_pdf_artifact_versions
            WHERE source_id = ? AND dataset_id = ? AND report_date = ?
              AND computed_sha256 = ?
            """,
            (*identity, computed_sha256),
        ).fetchone()

        if existing is not None:
            artifact_id = existing["artifact_id"]
            revision = existing["revision_number"]
            disposition = BPRPDFStoreDisposition.DUPLICATE
        else:
            latest = connection.execute(
                """
                SELECT COALESCE(MAX(revision_number), 0) AS revision
                FROM bpr_pdf_artifact_versions
                WHERE source_id = ? AND dataset_id = ? AND report_date = ?
                """,
                identity,
            ).fetchone()["revision"]
            revision = latest + 1
            artifact_id = str(uuid.uuid4())
            disposition = (
                BPRPDFStoreDisposition.NEW_SOURCE_REVISION
                if revision > 1 else BPRPDFStoreDisposition.STORED_NEW
            )
            connection.execute(
                """
                INSERT INTO bpr_pdf_artifact_versions (
                    artifact_id, source_id, dataset_id, report_date, revision_number,
                    published_at, retrieved_at, source_uri, license_notes, filename,
                    declared_sha256, computed_sha256, byte_count, payload,
                    intake_status, quarantine_reasons_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact_id, submission.source_id, submission.dataset_id,
                    report_date, revision, _iso(submission.published_at),
                    _iso(submission.retrieved_at), submission.source_uri,
                    submission.license_notes, submission.filename,
                    submission.declared_sha256, computed_sha256,
                    len(submission.payload), sqlite3.Binary(submission.payload),
                    decision.status.value, json.dumps(reasons),
                ),
            )

        connection.execute(
            """
            INSERT INTO bpr_pdf_intake_events (
                event_id, artifact_id, request_fingerprint, disposition,
                intake_status, reasons_json, envelope_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()), artifact_id, fingerprint, disposition,
                decision.status.value, json.dumps(reasons), envelope_json,
            ),
        )
        connection.execute("RELEASE SAVEPOINT bpr_pdf_store")
        return BPRPDFStoreResult(artifact_id, disposition, revision, decision)
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT bpr_pdf_store")
        connection.execute("RELEASE SAVEPOINT bpr_pdf_store")
        raise


def get_bpr_pdf_artifact(connection, artifact_id):
    """Return an immutable artifact row, including its exact original bytes."""
    return connection.execute(
        "SELECT * FROM bpr_pdf_artifact_versions WHERE artifact_id = ?",
        (artifact_id,),
    ).fetchone()


def list_bpr_pdf_revisions(connection, source_id, dataset_id, report_date):
    """List immutable source revisions without interpreting their contents."""
    return connection.execute(
        """
        SELECT artifact_id, revision_number, computed_sha256, intake_status,
               byte_count, published_at, retrieved_at, created_at
        FROM bpr_pdf_artifact_versions
        WHERE source_id = ? AND dataset_id = ? AND report_date = ?
        ORDER BY revision_number ASC
        """,
        (source_id, dataset_id, _iso(report_date)),
    ).fetchall()
