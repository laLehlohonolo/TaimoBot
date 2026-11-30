"""Fail-closed envelope checks for raw CFTC COT/BPR source artifacts.

This boundary preserves source bytes and provenance metadata without parsing
positions, calculating indicators, resolving contract mappings, or authorizing
signals, backtests, paper orders, or live execution. Durable storage and network
fetching are deliberately outside this first intake-contract slice.
"""
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
import hashlib
import re
from urllib.parse import urlparse

from app.institutional_positioning.contracts import ReportFamily


_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")


class RawIntakeStatus(str, Enum):
    ACCEPTED_FOR_QUARANTINED_STORAGE = "ACCEPTED_FOR_QUARANTINED_STORAGE"
    QUARANTINED = "QUARANTINED"


class RawIntakeReason(str, Enum):
    EMPTY_PAYLOAD = "EMPTY_PAYLOAD"
    PAYLOAD_NOT_BYTES = "PAYLOAD_NOT_BYTES"
    HASH_MISSING_OR_MALFORMED = "HASH_MISSING_OR_MALFORMED"
    HASH_MISMATCH = "HASH_MISMATCH"
    INVALID_SOURCE_ID = "INVALID_SOURCE_ID"
    INVALID_DATASET_ID = "INVALID_DATASET_ID"
    INVALID_REPORT_FAMILY = "INVALID_REPORT_FAMILY"
    INVALID_REPORT_DATE = "INVALID_REPORT_DATE"
    INVALID_PUBLISHED_AT = "INVALID_PUBLISHED_AT"
    INVALID_RETRIEVED_AT = "INVALID_RETRIEVED_AT"
    RETRIEVED_BEFORE_PUBLICATION = "RETRIEVED_BEFORE_PUBLICATION"
    INVALID_SOURCE_UPDATED_AT = "INVALID_SOURCE_UPDATED_AT"
    SOURCE_UPDATE_BEFORE_PUBLICATION = "SOURCE_UPDATE_BEFORE_PUBLICATION"
    INVALID_SCHEMA_VERSION = "INVALID_SCHEMA_VERSION"
    INVALID_SOURCE_URI = "INVALID_SOURCE_URI"
    INVALID_LICENSE_NOTES = "INVALID_LICENSE_NOTES"


@dataclass(frozen=True)
class RawArtifactSubmission:
    """Unparsed source file plus the metadata supplied by its source adapter."""

    source_id: str
    dataset_id: str
    report_family: ReportFamily
    report_date: date
    published_at: datetime
    retrieved_at: datetime
    source_updated_at: datetime | None
    schema_version: str
    source_uri: str
    license_notes: str
    payload: bytes
    declared_sha256: str


@dataclass(frozen=True)
class RawIntakeDecision:
    status: RawIntakeStatus
    reasons: tuple[RawIntakeReason, ...]
    computed_sha256: str | None
    byte_count: int
    analysis_eligible: bool = False
    backtest_eligible: bool = False
    execution_eligible: bool = False

    @property
    def accepted(self) -> bool:
        return self.status is RawIntakeStatus.ACCEPTED_FOR_QUARANTINED_STORAGE


def _nonempty_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _aware_datetime(value) -> bool:
    return (
        isinstance(value, datetime)
        and value.tzinfo is not None
        and value.utcoffset() is not None
    )


def assess_raw_artifact(submission: RawArtifactSubmission) -> RawIntakeDecision:
    """Validate a raw artifact envelope; never parse or trust its contents.

    A successful decision means only that the bytes and envelope passed these
    intake checks and may be handed to a separately controlled storage layer.
    It does not mean the observations are mapped, fresh for a trading decision,
    or eligible for analysis.
    """
    reasons: list[RawIntakeReason] = []

    if not _nonempty_text(submission.source_id):
        reasons.append(RawIntakeReason.INVALID_SOURCE_ID)
    if not _nonempty_text(submission.dataset_id):
        reasons.append(RawIntakeReason.INVALID_DATASET_ID)
    if not isinstance(submission.report_family, ReportFamily):
        reasons.append(RawIntakeReason.INVALID_REPORT_FAMILY)
    if (
        not isinstance(submission.report_date, date)
        or isinstance(submission.report_date, datetime)
    ):
        reasons.append(RawIntakeReason.INVALID_REPORT_DATE)

    published_valid = _aware_datetime(submission.published_at)
    retrieved_valid = _aware_datetime(submission.retrieved_at)
    if not published_valid:
        reasons.append(RawIntakeReason.INVALID_PUBLISHED_AT)
    if not retrieved_valid:
        reasons.append(RawIntakeReason.INVALID_RETRIEVED_AT)
    if published_valid and retrieved_valid and submission.retrieved_at < submission.published_at:
        reasons.append(RawIntakeReason.RETRIEVED_BEFORE_PUBLICATION)

    if submission.source_updated_at is not None:
        if not _aware_datetime(submission.source_updated_at):
            reasons.append(RawIntakeReason.INVALID_SOURCE_UPDATED_AT)
        elif published_valid and submission.source_updated_at < submission.published_at:
            reasons.append(RawIntakeReason.SOURCE_UPDATE_BEFORE_PUBLICATION)

    if not _nonempty_text(submission.schema_version):
        reasons.append(RawIntakeReason.INVALID_SCHEMA_VERSION)
    if not _nonempty_text(submission.license_notes):
        reasons.append(RawIntakeReason.INVALID_LICENSE_NOTES)

    parsed_uri = urlparse(submission.source_uri) if isinstance(submission.source_uri, str) else None
    if (
        parsed_uri is None
        or parsed_uri.scheme != "https"
        or not parsed_uri.netloc
    ):
        reasons.append(RawIntakeReason.INVALID_SOURCE_URI)

    computed_hash = None
    byte_count = 0
    if not isinstance(submission.payload, bytes):
        reasons.append(RawIntakeReason.PAYLOAD_NOT_BYTES)
    else:
        byte_count = len(submission.payload)
        if byte_count == 0:
            reasons.append(RawIntakeReason.EMPTY_PAYLOAD)
        computed_hash = hashlib.sha256(submission.payload).hexdigest()

    if (
        not isinstance(submission.declared_sha256, str)
        or not _SHA256.fullmatch(submission.declared_sha256)
    ):
        reasons.append(RawIntakeReason.HASH_MISSING_OR_MALFORMED)
    elif computed_hash is not None and computed_hash.lower() != submission.declared_sha256.lower():
        reasons.append(RawIntakeReason.HASH_MISMATCH)

    status = (
        RawIntakeStatus.QUARANTINED
        if reasons
        else RawIntakeStatus.ACCEPTED_FOR_QUARANTINED_STORAGE
    )
    return RawIntakeDecision(
        status=status,
        reasons=tuple(reasons),
        computed_sha256=computed_hash,
        byte_count=byte_count,
    )
