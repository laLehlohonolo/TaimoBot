"""Quarantined structural parser for CFTC Disaggregated Combined CSV.

This schema is specifically Futures and Options Combined. Values remain raw
source strings; parsing does not calculate positioning or grant eligibility.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import csv
import io

from app.institutional_positioning.contracts import ReportFamily, PositionScope


class COTCombinedCsvParseError(ValueError):
    """Raised when a CSV artifact does not match the combined schema."""


SCHEMA_ID = "CFTC_PRE_DISAGGREGATED_FUTURES_AND_OPTIONS_COMBINED_V1"
REQUIRED_COLUMNS = frozenset({
    "id",
    "report_date_as_yyyy_mm_dd",
    "contract_market_name",
    "cftc_contract_market_code",
    "open_interest_all",
})
# CFTC PRE Disaggregated Combined current-position fields for all four cohorts.
# API field names are retained exactly, including the source's double underscore.
REQUIRED_POSITION_COLUMNS = frozenset({
    "prod_merc_positions_long",
    "prod_merc_positions_short",
    "swap_positions_long_all",
    "swap__positions_short_all",
    "swap__positions_spread_all",
    "m_money_positions_long_all",
    "m_money_positions_short_all",
    "m_money_positions_spread_all",
    "other_rept_positions_long_all",
    "other_rept_positions_short_all",
    "other_rept_positions_spread_all",
})


@dataclass(frozen=True)
class ParsedDisaggregatedCombinedCandidate:
    """One decoded source row, retained as a quarantined candidate."""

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
        raise COTCombinedCsvParseError(
            f"row {row_number}: required field {field!r} is empty"
        )
    return value.strip()


def _validate_nonnegative_integer_count(row, field, row_number):
    """Validate a CFTC count while leaving its original CSV text untouched."""
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise COTCombinedCsvParseError(
            f"row {row_number}: {field} must be a nonnegative integer count"
        )
    value = value.strip()
    try:
        numeric = Decimal(value)
    except InvalidOperation as exc:
        raise COTCombinedCsvParseError(
            f"row {row_number}: {field} must be a nonnegative integer count"
        ) from exc
    if not numeric.is_finite() or numeric < 0 or numeric != numeric.to_integral_value():
        raise COTCombinedCsvParseError(
            f"row {row_number}: {field} must be a nonnegative integer count"
        )


def parse_disaggregated_combined_csv(
    payload: bytes,
    *,
    report_family: ReportFamily,
    position_scope: PositionScope,
) -> tuple[ParsedDisaggregatedCombinedCandidate, ...]:
    """Parse the complete PRE Disaggregated Futures-and-Options Combined CSV.

    This parser rejects Futures Only, Legacy, TFF and BPR metadata. Any
    malformed row rejects the entire artifact; partial results are not returned.
    It does not apply contract mapping or perform position calculations.
    """
    if report_family is not ReportFamily.DISAGGREGATED:
        raise COTCombinedCsvParseError(
            "report family does not match Disaggregated schema"
        )
    if position_scope is not PositionScope.FUTURES_AND_OPTIONS_COMBINED:
        raise COTCombinedCsvParseError(
            "position scope does not match Futures and Options Combined schema"
        )
    if not isinstance(payload, bytes) or not payload:
        raise COTCombinedCsvParseError("CSV payload must be non-empty bytes")

    try:
        decoded = payload.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise COTCombinedCsvParseError("CSV payload is not valid UTF-8") from exc

    reader = csv.DictReader(io.StringIO(decoded, newline=""))
    headers = reader.fieldnames
    if not headers:
        raise COTCombinedCsvParseError("CSV header row is missing")
    if len(headers) != len(set(headers)):
        raise COTCombinedCsvParseError("CSV contains duplicate column names")

    missing = (REQUIRED_COLUMNS | REQUIRED_POSITION_COLUMNS).difference(headers)
    if missing:
        raise COTCombinedCsvParseError(
            "CSV schema is missing required identifier or cohort-position columns: "
            + ", ".join(sorted(missing))
        )

    candidates = []
    seen_ids = set()
    for row_number, row in enumerate(reader, start=2):
        if None in row:
            raise COTCombinedCsvParseError(
                f"row {row_number}: more values than header columns"
            )
        if any(value is None for value in row.values()):
            raise COTCombinedCsvParseError(
                f"row {row_number}: fewer values than header columns"
            )

        record_id = _required_text(row, "id", row_number)
        if record_id in seen_ids:
            raise COTCombinedCsvParseError(
                f"row {row_number}: duplicate source record id"
            )
        seen_ids.add(record_id)

        date_value = row.get("report_date_as_yyyy_mm_dd")
        if not isinstance(date_value, str) or not date_value.strip():
            raise COTCombinedCsvParseError(
                f"row {row_number}: report date is required"
            )
        date_text = date_value.strip()
        try:
            if len(date_text) != 10:
                raise ValueError("date must contain exactly 10 characters")
            report_date = date.fromisoformat(date_text)
        except ValueError as exc:
            raise COTCombinedCsvParseError(
                f"row {row_number}: report date is not ISO YYYY-MM-DD"
            ) from exc

        market_name = _required_text(row, "contract_market_name", row_number)
        contract_code = _required_text(
            row, "cftc_contract_market_code", row_number
        )
        if not contract_code.isdigit():
            raise COTCombinedCsvParseError(
                f"row {row_number}: CFTC contract market code must be numeric text"
            )

        open_interest_text = _required_text(row, "open_interest_all", row_number)
        try:
            open_interest = int(open_interest_text)
        except ValueError as exc:
            raise COTCombinedCsvParseError(
                f"row {row_number}: open interest must be an integer"
            ) from exc
        if open_interest < 0:
            raise COTCombinedCsvParseError(
                f"row {row_number}: open interest cannot be negative"
            )

        for field in REQUIRED_POSITION_COLUMNS:
            _validate_nonnegative_integer_count(row, field, row_number)

        candidates.append(ParsedDisaggregatedCombinedCandidate(
            schema_id=SCHEMA_ID,
            source_record_id=record_id,
            report_date=report_date,
            contract_market_name=market_name,
            contract_market_code=contract_code,
            open_interest=open_interest,
            raw_fields=tuple((key, row[key]) for key in headers),
        ))

    if not candidates:
        raise COTCombinedCsvParseError("CSV contains no data rows")
    return tuple(candidates)
