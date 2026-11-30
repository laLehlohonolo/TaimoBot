"""Append-only SQLite storage for raw COT/BPR source artifacts.

This module stores original bytes and intake provenance only. It does not parse
records, resolve contracts, calculate positioning, or authorize analysis/trading.
"""
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import sqlite3
import uuid

from app.institutional_positioning.raw_intake import (
    RawArtifactSubmission,
    RawIntakeDecision,
    RawIntakeStatus,
    assess_raw_artifact,
)


class RawArtifactStoreDisposition(str, Enum):
    STORED_NEW = "STORED_NEW"
    DUPLICATE = "DUPLICATE"
    NEW_SOURCE_REVISION = "NEW_SOURCE_REVISION"


@dataclass(frozen=True)
class RawArtifactStoreResult:
    artifact_id: str
    disposition: RawArtifactStoreDisposition
    revision_number: int
    intake_decision: RawIntakeDecision


def init_raw_artifact_store(connection):
    """Create append-only raw artifact and intake-event tables."""
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS raw_cot_artifact_versions (
            artifact_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            dataset_id TEXT NOT NULL,
            report_family TEXT NOT NULL,
            report_date TEXT NOT NULL,
            revision_number INTEGER NOT NULL CHECK (revision_number > 0),
            published_at TEXT NOT NULL,
            retrieved_at TEXT NOT NULL,
            source_updated_at TEXT,
            schema_version TEXT NOT NULL,
            source_uri TEXT NOT NULL,
            license_notes TEXT NOT NULL,
            declared_sha256 TEXT NOT NULL,
            computed_sha256 TEXT NOT NULL,
            payload BLOB NOT NULL,
            intake_status TEXT NOT NULL CHECK (
                intake_status IN (
                    'ACCEPTED_FOR_QUARANTINED_STORAGE',
                    'QUARANTINED'
                )
            ),
            quarantine_reasons_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (
                source_id, dataset_id, report_family, report_date,
                computed_sha256
            ),
            UNIQUE (
                source_id, dataset_id, report_family, report_date,
                revision_number
            )
        );

        CREATE INDEX IF NOT EXISTS idx_raw_cot_artifacts_report
            ON raw_cot_artifact_versions(
                source_id, dataset_id, report_family, report_date
            );

        CREATE INDEX IF NOT EXISTS idx_raw_cot_artifacts_status
            ON raw_cot_artifact_versions(intake_status, created_at);

        CREATE TABLE IF NOT EXISTS raw_cot_intake_events (
            event_id TEXT PRIMARY KEY,
            artifact_id TEXT NOT NULL,
            request_fingerprint TEXT NOT NULL UNIQUE,
            disposition TEXT NOT NULL CHECK (
                disposition IN ('STORED_NEW', 'DUPLICATE', 'NEW_SOURCE_REVISION')
            ),
            intake_status TEXT NOT NULL CHECK (
                intake_status IN (
                    'ACCEPTED_FOR_QUARANTINED_STORAGE',
                    'QUARANTINED'
                )
            ),
            reasons_json TEXT NOT NULL,
            envelope_json TEXT NOT NULL,
            received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (artifact_id)
                REFERENCES raw_cot_artifact_versions(artifact_id)
        );

        CREATE INDEX IF NOT EXISTS idx_raw_cot_events_artifact
            ON raw_cot_intake_events(artifact_id, received_at);

        CREATE TRIGGER IF NOT EXISTS raw_cot_artifacts_no_update
        BEFORE UPDATE ON raw_cot_artifact_versions
        BEGIN
            SELECT RAISE(ABORT, 'raw COT artifact versions are append-only');
        END;

        CREATE TRIGGER IF NOT EXISTS raw_cot_artifacts_no_delete
        BEFORE DELETE ON raw_cot_artifact_versions
        BEGIN
            SELECT RAISE(ABORT, 'raw COT artifact versions are append-only');
        END;

        CREATE TRIGGER IF NOT EXISTS raw_cot_events_no_update
        BEFORE UPDATE ON raw_cot_intake_events
        BEGIN
            SELECT RAISE(ABORT, 'raw COT intake events are append-only');
        END;

        CREATE TRIGGER IF NOT EXISTS raw_cot_events_no_delete
        BEFORE DELETE ON raw_cot_intake_events
        BEGIN
            SELECT RAISE(ABORT, 'raw COT intake events are append-only');
        END;
        """
    )


def _iso(value):
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _envelope(submission):
    return {
        "source_id": submission.source_id,
        "dataset_id": submission.dataset_id,
        "report_family": getattr(submission.report_family, "value", str(submission.report_family)),
        "report_date": _iso(submission.report_date),
        "published_at": _iso(submission.published_at),
        "retrieved_at": _iso(submission.retrieved_at),
        "source_updated_at": _iso(submission.source_updated_at),
        "schema_version": submission.schema_version,
        "source_uri": submission.source_uri,
        "license_notes": submission.license_notes,
        "declared_sha256": submission.declared_sha256,
    }


def store_raw_artifact(connection, submission: RawArtifactSubmission):
    """Persist a raw artifact idempotently and append its intake decision.

    The same source/report/content hash resolves to the original artifact ID.
    Different content hashes for the same source/report are retained as new,
    immutable revisions. Every distinct envelope submission receives one
    append-only event; an identical retry creates no duplicate event.
    """
    decision = assess_raw_artifact(submission)
    if not isinstance(submission.payload, bytes):
        raise ValueError("Raw artifact storage requires original payload bytes.")
    if decision.computed_sha256 is None:
        raise ValueError("A raw artifact must have a computed SHA-256 digest.")

    family = getattr(submission.report_family, "value", str(submission.report_family))
    report_date = _iso(submission.report_date)
    envelope = _envelope(submission)
    envelope_json = json.dumps(envelope, sort_keys=True, separators=(",", ":"))
    fingerprint_source = {
        "envelope": envelope,
        "computed_sha256": decision.computed_sha256,
        "intake_status": decision.status.value,
        "reasons": [reason.value for reason in decision.reasons],
    }
    request_fingerprint = hashlib.sha256(
        json.dumps(fingerprint_source, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    # A savepoint keeps this operation composable with callers that already
    # have an outer transaction, while making the artifact/event pair atomic.
    connection.execute("SAVEPOINT raw_cot_store")
    try:
        existing_event = connection.execute(
            """
            SELECT event_id, artifact_id
            FROM raw_cot_intake_events
            WHERE request_fingerprint = ?
            """,
            (request_fingerprint,),
        ).fetchone()
        if existing_event is not None:
            artifact = connection.execute(
                """
                SELECT revision_number, intake_status, quarantine_reasons_json
                FROM raw_cot_artifact_versions WHERE artifact_id = ?
                """,
                (existing_event["artifact_id"],),
            ).fetchone()
            reasons = tuple()
            # The current call's assessment is authoritative for the returned
            # decision; the stored event remains the durable original record.
            result = RawArtifactStoreResult(
                artifact_id=existing_event["artifact_id"],
                disposition=RawArtifactStoreDisposition.DUPLICATE,
                revision_number=artifact["revision_number"],
                intake_decision=decision,
            )
            connection.execute("RELEASE SAVEPOINT raw_cot_store")
            return result

        identity = (
            submission.source_id, submission.dataset_id, family, report_date
        )
        existing_version = connection.execute(
            """
            SELECT artifact_id, revision_number
            FROM raw_cot_artifact_versions
            WHERE source_id = ? AND dataset_id = ? AND report_family = ?
              AND report_date = ? AND computed_sha256 = ?
            """,
            (*identity, decision.computed_sha256),
        ).fetchone()

        if existing_version is not None:
            artifact_id = existing_version["artifact_id"]
            revision_number = existing_version["revision_number"]
            disposition = RawArtifactStoreDisposition.DUPLICATE
        else:
            latest = connection.execute(
                """
                SELECT COALESCE(MAX(revision_number), 0) AS latest_revision
                FROM raw_cot_artifact_versions
                WHERE source_id = ? AND dataset_id = ? AND report_family = ?
                  AND report_date = ?
                """,
                identity,
            ).fetchone()
            revision_number = latest["latest_revision"] + 1
            artifact_id = str(uuid.uuid4())
            disposition = (
                RawArtifactStoreDisposition.NEW_SOURCE_REVISION
                if revision_number > 1
                else RawArtifactStoreDisposition.STORED_NEW
            )
            connection.execute(
                """
                INSERT INTO raw_cot_artifact_versions (
                    artifact_id, source_id, dataset_id, report_family,
                    report_date, revision_number, published_at, retrieved_at,
                    source_updated_at, schema_version, source_uri, license_notes,
                    declared_sha256, computed_sha256, payload, intake_status,
                    quarantine_reasons_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact_id, submission.source_id, submission.dataset_id,
                    family, report_date, revision_number,
                    _iso(submission.published_at), _iso(submission.retrieved_at),
                    _iso(submission.source_updated_at), submission.schema_version,
                    submission.source_uri, submission.license_notes,
                    submission.declared_sha256, decision.computed_sha256,
                    sqlite3.Binary(submission.payload), decision.status.value,
                    json.dumps([reason.value for reason in decision.reasons]),
                ),
            )

        connection.execute(
            """
            INSERT INTO raw_cot_intake_events (
                event_id, artifact_id, request_fingerprint, disposition,
                intake_status, reasons_json, envelope_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()), artifact_id, request_fingerprint,
                disposition.value, decision.status.value,
                json.dumps([reason.value for reason in decision.reasons]),
                envelope_json,
            ),
        )
        connection.execute("RELEASE SAVEPOINT raw_cot_store")
        return RawArtifactStoreResult(
            artifact_id=artifact_id,
            disposition=disposition,
            revision_number=revision_number,
            intake_decision=decision,
        )
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT raw_cot_store")
        connection.execute("RELEASE SAVEPOINT raw_cot_store")
        raise


def get_raw_artifact(connection, artifact_id):
    """Return one immutable artifact row, including the exact original bytes."""
    return connection.execute(
        "SELECT * FROM raw_cot_artifact_versions WHERE artifact_id = ?",
        (artifact_id,),
    ).fetchone()


def list_raw_artifact_revisions(connection, source_id, dataset_id, report_family, report_date):
    """List source versions in revision order; never interpret their contents."""
    family = getattr(report_family, "value", str(report_family))
    return connection.execute(
        """
        SELECT artifact_id, revision_number, computed_sha256, intake_status,
               published_at, retrieved_at, source_updated_at, created_at
        FROM raw_cot_artifact_versions
        WHERE source_id = ? AND dataset_id = ? AND report_family = ?
          AND report_date = ?
        ORDER BY revision_number ASC
        """,
        (source_id, dataset_id, family, _iso(report_date)),
    ).fetchall()

