"""Source-specific, immutable Bank Participation Report observations.

BPR is a monthly CFTC report, separate from COT. It reports aggregate U.S.
and Non-U.S. bank positions. This module validates source evidence only; it
does not infer suppressed counts, calculate positioning signals, or authorize
analysis, backtesting, or execution.
"""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from urllib.parse import urlparse


class BPRValidationError(ValueError):
    """Raised when a BPR source observation violates its typed contract."""


class BPRReportType(str, Enum):
    FUTURES = "FUTURES"
    GROSS_OPTIONS = "GROSS_OPTIONS"


class BPRBankType(str, Enum):
    US_BANKS = "US_BANKS"
    NON_US_BANKS = "NON_US_BANKS"


_FUTURES_FIELDS = {
    "long_futures", "long_futures_percent",
    "short_futures", "short_futures_percent", "open_interest",
}
_OPTIONS_FIELDS = {
    "long_calls", "long_calls_percent", "short_calls", "short_calls_percent",
    "call_open_interest", "long_puts", "long_puts_percent",
    "short_puts", "short_puts_percent", "put_open_interest",
}
_PERCENT_FIELDS = {
    "long_futures_percent", "short_futures_percent",
    "long_calls_percent", "short_calls_percent",
    "long_puts_percent", "short_puts_percent",
}
_COUNT_FIELDS = (_FUTURES_FIELDS | _OPTIONS_FIELDS) - _PERCENT_FIELDS


def _decimal_field(name, value):
    if not isinstance(value, str) or not value.strip():
        raise BPRValidationError(name + " must be a non-empty numeric source string.")
    try:
        number = Decimal(value.strip().replace(",", ""))
    except (InvalidOperation, ValueError):
        raise BPRValidationError(name + " must be a valid decimal value.") from None
    if not number.is_finite() or number < 0:
        raise BPRValidationError(name + " must be finite and non-negative.")
    if name in _COUNT_FIELDS and number != number.to_integral_value():
        raise BPRValidationError(name + " must be a whole-number count.")
    if name in _PERCENT_FIELDS and number > 100:
        raise BPRValidationError(name + " must not exceed 100 percent.")
    return value


@dataclass(frozen=True)
class BPRSourceObservation:
    """One bank-category row from a monthly Futures or gross Options BPR."""

    report_type: BPRReportType
    bank_type: BPRBankType
    report_date: date
    commodity: str
    metrics: tuple[tuple[str, str], ...]
    bank_count: int | None
    market_total_bank_count: int | None
    source_document_uri: str
    source_document_sha256: str
    published_at: datetime
    retrieved_at: datetime
    schema_version: str = "CFTC_BPR_SOURCE_ROW_V1"

    def __post_init__(self):
        if not isinstance(self.report_type, BPRReportType):
            raise BPRValidationError("report_type must be a BPRReportType.")
        if not isinstance(self.bank_type, BPRBankType):
            raise BPRValidationError("bank_type must be a BPRBankType.")
        if isinstance(self.report_date, datetime) or not isinstance(self.report_date, date):
            raise BPRValidationError("report_date must be a calendar date.")
        if not isinstance(self.commodity, str) or not self.commodity.strip():
            raise BPRValidationError("commodity must be non-empty.")
        if not isinstance(self.metrics, tuple):
            raise BPRValidationError("metrics must be an immutable tuple of key/value pairs.")
        expected = _FUTURES_FIELDS if self.report_type is BPRReportType.FUTURES else _OPTIONS_FIELDS
        keys = [item[0] for item in self.metrics if isinstance(item, tuple) and len(item) == 2]
        if len(keys) != len(self.metrics) or len(keys) != len(set(keys)):
            raise BPRValidationError("metrics must contain unique two-item key/value pairs.")
        if set(keys) != expected:
            raise BPRValidationError("metrics do not match the selected BPR report type.")
        for name, value in self.metrics:
            _decimal_field(name, value)
        if self.bank_count is not None and (
            not isinstance(self.bank_count, int) or isinstance(self.bank_count, bool) or self.bank_count < 0
        ):
            raise BPRValidationError("bank_count must be a non-negative integer or None.")
        if self.market_total_bank_count is not None and (
            not isinstance(self.market_total_bank_count, int)
            or isinstance(self.market_total_bank_count, bool)
            or self.market_total_bank_count < 0
        ):
            raise BPRValidationError("market_total_bank_count must be a non-negative integer or None.")
        if self.bank_count is None and self.market_total_bank_count is None:
            raise BPRValidationError(
                "A suppressed category bank count must remain None and retain the disclosed market total."
            )
        if not isinstance(self.source_document_uri, str):
            raise BPRValidationError("source_document_uri must be an absolute HTTPS URL.")
        parsed_uri = urlparse(self.source_document_uri)
        if parsed_uri.scheme != "https" or not parsed_uri.netloc:
            raise BPRValidationError("source_document_uri must be an absolute HTTPS URL.")
        if not isinstance(self.source_document_sha256, str) or len(self.source_document_sha256) != 64:
            raise BPRValidationError("source_document_sha256 must be a 64-character SHA-256 digest.")
        try:
            int(self.source_document_sha256, 16)
        except ValueError:
            raise BPRValidationError("source_document_sha256 must be hexadecimal.") from None
        for field_name, timestamp in (("published_at", self.published_at), ("retrieved_at", self.retrieved_at)):
            if not isinstance(timestamp, datetime) or timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise BPRValidationError(field_name + " must be a timezone-aware datetime.")
        if self.retrieved_at < self.published_at:
            raise BPRValidationError("retrieved_at cannot precede published_at.")
        if not isinstance(self.schema_version, str) or not self.schema_version.strip():
            raise BPRValidationError("schema_version must be non-empty.")

    @property
    def metrics_by_name(self):
        """Return a fresh mapping while keeping the stored source record immutable."""
        return dict(self.metrics)
