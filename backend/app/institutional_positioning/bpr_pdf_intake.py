"""Quarantined intake envelope for original monthly CFTC BPR PDF files.

This boundary validates provenance and PDF container markers only. It does not
open, parse, render, extract, OCR, interpret, or persist the document.
"""
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
import hashlib
import re
import unicodedata
from urllib.parse import urlparse


_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
_MAX_PDF_BYTES = 25 * 1024 * 1024
_WINDOWS_RESERVED_PDF_STEMS = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{number}"
    for prefix in ("COM", "LPT")
    for number in range(1, 10)
} | {
    f"{prefix}{suffix}"
    for prefix in ("COM", "LPT")
    for suffix in ("¹", "²", "³")
}
_ALLOWED_HOST = "cftc.gov"


def _normalized_dns_hostname(hostname: str) -> str | None:
    """Return a valid ASCII DNS hostname, allowing one final root dot."""
    if not isinstance(hostname, str) or not hostname:
        return None
    normalized = hostname[:-1] if hostname.endswith(".") else hostname
    if not normalized or len(normalized) > 253:
        return None
    labels = normalized.split(".")
    label_pattern = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
    if any(not label_pattern.fullmatch(label) for label in labels):
        return None
    return normalized.lower()


class BPRPDFIntakeStatus(str, Enum):
    ACCEPTED_FOR_QUARANTINE = "ACCEPTED_FOR_QUARANTINE"
    QUARANTINED = "QUARANTINED"


class BPRPDFIntakeReason(str, Enum):
    INVALID_SOURCE_ID = "INVALID_SOURCE_ID"
    INVALID_DATASET_ID = "INVALID_DATASET_ID"
    INVALID_REPORT_DATE = "INVALID_REPORT_DATE"
    INVALID_PUBLISHED_AT = "INVALID_PUBLISHED_AT"
    INVALID_RETRIEVED_AT = "INVALID_RETRIEVED_AT"
    RETRIEVED_BEFORE_PUBLICATION = "RETRIEVED_BEFORE_PUBLICATION"
    INVALID_SOURCE_URI = "INVALID_SOURCE_URI"
    INVALID_LICENSE_NOTES = "INVALID_LICENSE_NOTES"
    INVALID_FILENAME = "INVALID_FILENAME"
    PAYLOAD_NOT_BYTES = "PAYLOAD_NOT_BYTES"
    EMPTY_PAYLOAD = "EMPTY_PAYLOAD"
    PDF_SIGNATURE_MISSING = "PDF_SIGNATURE_MISSING"
    PDF_TOO_LARGE = "PDF_TOO_LARGE"
    HASH_MISSING_OR_MALFORMED = "HASH_MISSING_OR_MALFORMED"
    HASH_MISMATCH = "HASH_MISMATCH"


@dataclass(frozen=True)
class BPRPDFArtifactSubmission:
    """Original monthly BPR PDF and the provenance asserted by its adapter."""

    source_id: str
    dataset_id: str
    report_date: date
    published_at: datetime
    retrieved_at: datetime
    source_uri: str
    license_notes: str
    filename: str
    payload: bytes
    declared_sha256: str


@dataclass(frozen=True)
class BPRPDFIntakeDecision:
    status: BPRPDFIntakeStatus
    reasons: tuple[BPRPDFIntakeReason, ...]
    computed_sha256: str | None
    byte_count: int
    analysis_eligible: bool = False
    backtest_eligible: bool = False
    execution_eligible: bool = False

    @property
    def accepted(self) -> bool:
        return self.status is BPRPDFIntakeStatus.ACCEPTED_FOR_QUARANTINE


def _nonempty(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _aware(value) -> bool:
    return (
        isinstance(value, datetime)
        and value.tzinfo is not None
        and value.utcoffset() is not None
    )


def assess_bpr_pdf_artifact(
    submission: BPRPDFArtifactSubmission,
) -> BPRPDFIntakeDecision:
    """Validate metadata, PDF signature and digest; never inspect PDF contents."""
    reasons: list[BPRPDFIntakeReason] = []

    if not _nonempty(submission.source_id):
        reasons.append(BPRPDFIntakeReason.INVALID_SOURCE_ID)
    if not _nonempty(submission.dataset_id):
        reasons.append(BPRPDFIntakeReason.INVALID_DATASET_ID)
    if (
        not isinstance(submission.report_date, date)
        or isinstance(submission.report_date, datetime)
    ):
        reasons.append(BPRPDFIntakeReason.INVALID_REPORT_DATE)

    published_valid = _aware(submission.published_at)
    retrieved_valid = _aware(submission.retrieved_at)
    if not published_valid:
        reasons.append(BPRPDFIntakeReason.INVALID_PUBLISHED_AT)
    if not retrieved_valid:
        reasons.append(BPRPDFIntakeReason.INVALID_RETRIEVED_AT)
    if published_valid and retrieved_valid and submission.retrieved_at < submission.published_at:
        reasons.append(BPRPDFIntakeReason.RETRIEVED_BEFORE_PUBLICATION)

    # Reject parser-normalized characters before URL parsing. Non-ASCII path
    # data must be percent-encoded; literal backslashes and malformed escapes
    # are not accepted as URI syntax.
    raw_uri = submission.source_uri
    uri_has_forbidden_chars = (
        not isinstance(raw_uri, str)
        or any(ord(char) <= 0x20 or ord(char) >= 0x7F for char in raw_uri)
        or "\\" in raw_uri
        or bool(re.search(r"%(?![0-9A-Fa-f]{2})", raw_uri))
    )
    try:
        parsed = urlparse(raw_uri) if not uri_has_forbidden_chars else None
        raw_host = parsed.hostname if parsed is not None else None
        host = _normalized_dns_hostname(raw_host) if raw_host is not None else None
        port = parsed.port if parsed is not None else None
    except ValueError:
        parsed = None
        host = None
        port = None

    if (
        parsed is None
        or parsed.scheme != "https"
        or host is None
        or not (host == _ALLOWED_HOST or host.endswith("." + _ALLOWED_HOST))
        or port not in (None, 443)
        or parsed.netloc.endswith(":")
        or parsed.username is not None
        or parsed.password is not None
    ):
        reasons.append(BPRPDFIntakeReason.INVALID_SOURCE_URI)

    if not _nonempty(submission.license_notes):
        reasons.append(BPRPDFIntakeReason.INVALID_LICENSE_NOTES)
    filename = submission.filename
    filename_stem = (
        filename[:-4]
        if isinstance(filename, str) and filename.lower().endswith(".pdf")
        else ""
    )
    if (
        not _nonempty(filename)
        or filename != filename.strip()
        or any(ord(char) < 0x20 or ord(char) == 0x7F or unicodedata.category(char) in {"Cc", "Cf"} for char in filename)
        or not filename.lower().endswith(".pdf")
        or len(filename) <= 4
        or "/" in filename
        or "\\" in filename
        or any(char in '< >:"|?*'.replace(" ", "") for char in filename)
        or filename in {".", ".."}
        or filename_stem.endswith((" ", "."))
        or filename_stem.rstrip(" .").upper() in _WINDOWS_RESERVED_PDF_STEMS
    ):
        reasons.append(BPRPDFIntakeReason.INVALID_FILENAME)

    computed_hash = None
    byte_count = 0
    if not isinstance(submission.payload, bytes):
        reasons.append(BPRPDFIntakeReason.PAYLOAD_NOT_BYTES)
    else:
        byte_count = len(submission.payload)
        if byte_count == 0:
            reasons.append(BPRPDFIntakeReason.EMPTY_PAYLOAD)
        else:
            if not submission.payload.startswith(b"%PDF-"):
                reasons.append(BPRPDFIntakeReason.PDF_SIGNATURE_MISSING)
            if byte_count > _MAX_PDF_BYTES:
                reasons.append(BPRPDFIntakeReason.PDF_TOO_LARGE)
            computed_hash = hashlib.sha256(submission.payload).hexdigest()

    if (
        not isinstance(submission.declared_sha256, str)
        or not _SHA256.fullmatch(submission.declared_sha256)
    ):
        reasons.append(BPRPDFIntakeReason.HASH_MISSING_OR_MALFORMED)
    elif computed_hash is not None and computed_hash.lower() != submission.declared_sha256.lower():
        reasons.append(BPRPDFIntakeReason.HASH_MISMATCH)

    return BPRPDFIntakeDecision(
        status=(
            BPRPDFIntakeStatus.QUARANTINED
            if reasons
            else BPRPDFIntakeStatus.ACCEPTED_FOR_QUARANTINE
        ),
        reasons=tuple(reasons),
        computed_sha256=computed_hash,
        byte_count=byte_count,
    )
