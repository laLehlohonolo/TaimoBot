"""Quarantined structural parser for the CFTC Disaggregated Futures Only CSV.

This module decodes and validates the source row envelope only. It preserves
all original CSV fields as strings and does not calculate positioning,
resolve contract mappings, create eligible observations, or authorize use.
"""
from dataclasses import dataclass
from datetime import date
import csv
import io

from app.institutional_positioning.contracts import ReportFamily, PositionScope


class COTCsvParseError(ValueError):
    """Raised when a CSV artifact does not match the declared source schema."""


SCHEMA_ID = "CFTC_PRE_DISAGGREGATED_FUTURES_ONLY_V1"
REQUIRED_COLUMNS = frozenset({
    "id",
    "report_date_as_yyyy_mm_dd",
    "contract_market_name",
    "cftc_contract_market_code",
    "open_interest_all",
})


@dataclass(frozen=True)
class ParsedCOTCandidate:
    """One structurally decoded row; raw source values remain unchanged."""

    schema_id: str
    source_record_id: str
    report_date: date
    contract_market_name: str
    contract_market_code: str
    open_interest: int
    raw_fields: tuple[tuple[str, str], ...]
    analysis_eligible: bool = False
    backtest_eligible: bool = False
    execution_eligible: bool = False


def _required_text(row, field, row_number):
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise COTCsvParseError(
            f"row {row_number}: required field {field!r} is empty"
        )
    return value.strip()


def parse_disaggregated_futures_only_csv(
    payload: bytes,
    *,
    report_family: ReportFamily,
    position_scope: PositionScope,
) -> tuple[ParsedCOTCandidate, ...]:
    """Parse a complete PRE Disaggregated Futures Only CSV into quarantined rows.

    Caller-supplied family/scope metadata must match this parser's fixed schema.
    Any malformed row rejects the entire artifact; partial results are never
    returned. No field is promoted into an analysis-eligible observation.
    """
    if report_family is not ReportFamily.DISAGGREGATED:
        raise COTCsvParseError("report family does not match Disaggregated schema")
    if position_scope is not PositionScope.FUTURES_ONLY:
        raise COTCsvParseError("position scope does not match Futures Only schema")
    if not isinstance(payload, bytes) or not payload:
        raise COTCsvParseError("CSV payload must be non-empty bytes")

    try:
        decoded = payload.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise COTCsvParseError("CSV payload is not valid UTF-8") from exc

    reader = csv.DictReader(io.StringIO(decoded, newline=""))
    headers = reader.fieldnames
    if not headers:
        raise COTCsvParseError("CSV header row is missing")
    if len(headers) != len(set(headers)):
        raise COTCsvParseError("CSV contains duplicate column names")

    missing = REQUIRED_COLUMNS.difference(headers)
    if missing:
        raise COTCsvParseError(
            "CSV schema is missing required columns: " + ", ".join(sorted(missing))
        )

    candidates = []
    seen_ids = set()
    for row_number, row in enumerate(reader, start=2):
        if None in row:
            raise COTCsvParseError(f"row {row_number}: more values than header columns")
        if any(value is None for value in row.values()):
            raise COTCsvParseError(f"row {row_number}: fewer values than header columns")

        record_id = _required_text(row, "id", row_number)
        if record_id in seen_ids:
            raise COTCsvParseError(f"row {row_number}: duplicate source record id")
        seen_ids.add(record_id)

        report_date_value = row.get("report_date_as_yyyy_mm_dd")
        if not isinstance(report_date_value, str) or not report_date_value.strip():
            raise COTCsvParseError(
                f"row {row_number}: report date is required"
            )
        report_date_text = report_date_value.strip()
        try:
            if len(report_date_text) != 10:
                raise ValueError("date must contain exactly 10 characters")
            report_date = date.fromisoformat(report_date_text)
        except ValueError as exc:
            raise COTCsvParseError(
                f"row {row_number}: report date is not ISO YYYY-MM-DD"
            ) from exc

        market_name = _required_text(row, "contract_market_name", row_number)
        contract_code = _required_text(
            row, "cftc_contract_market_code", row_number
        )
        if not contract_code.isdigit():
            raise COTCsvParseError(
                f"row {row_number}: CFTC contract market code must be numeric text"
            )

        open_interest_text = _required_text(row, "open_interest_all", row_number)
        try:
            open_interest = int(open_interest_text)
        except ValueError as exc:
            raise COTCsvParseError(
                f"row {row_number}: open interest must be an integer"
            ) from exc
        if open_interest < 0:
            raise COTCsvParseError(
                f"row {row_number}: open interest cannot be negative"
            )

        candidates.append(ParsedCOTCandidate(
            schema_id=SCHEMA_ID,
            source_record_id=record_id,
            report_date=report_date,
            contract_market_name=market_name,
            contract_market_code=contract_code,
            open_interest=open_interest,
            raw_fields=tuple((key, row[key]) for key in headers),
        ))

    if not candidates:
        raise COTCsvParseError("CSV contains no data rows")
    return tuple(candidates)
