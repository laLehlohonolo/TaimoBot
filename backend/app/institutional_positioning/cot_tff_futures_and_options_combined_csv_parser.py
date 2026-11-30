"""Quarantined structural parser for the CFTC TFF Futures and Options Combined CSV.

The parser preserves original source fields and validates the TFF cohort
position columns. It does not calculate net positions, create signals, or grant
analysis, backtest, or execution eligibility.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import csv
import io

from app.institutional_positioning.contracts import ReportFamily, PositionScope


class COTTFFCombinedCsvParseError(ValueError):
    """Raised when an artifact does not match the TFF Combined schema."""


DATASET_ID = "yw9f-hn96"
SCHEMA_ID = "CFTC_PRE_TFF_FUTURES_AND_OPTIONS_COMBINED_V1"

REQUIRED_COLUMNS = frozenset({
    "id",
    "report_date_as_yyyy_mm_dd",
    "contract_market_name",
    "cftc_contract_market_code",
    "open_interest_all",
})

# Exact PRE API fields for all five TFF classifications and total reportable
# positions. The Combined dataset is a distinct scope from Futures Only.
REQUIRED_POSITION_COLUMNS = frozenset({
    "dealer_positions_long_all",
    "dealer_positions_short_all",
    "dealer_positions_spread_all",
    "asset_mgr_positions_long",
    "asset_mgr_positions_short",
    "asset_mgr_positions_spread",
    "lev_money_positions_long",
    "lev_money_positions_short",
    "lev_money_positions_spread",
    "other_rept_positions_long",
    "other_rept_positions_short",
    "other_rept_positions_spread",
    "tot_rept_positions_long",
    "tot_rept_positions_short",
    "nonrept_positions_long",
    "nonrept_positions_short",
})


@dataclass(frozen=True)
class ParsedTFFFuturesAndOptionsCombinedCandidate:
    """One decoded TFF Combined row retained as quarantined evidence."""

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
        raise COTTFFCombinedCsvParseError(
            f"row {row_number}: required field {field!r} is empty"
        )
    return value.strip()


def _validate_count(row, field, row_number):
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise COTTFFCombinedCsvParseError(
            f"row {row_number}: {field} must be a nonnegative integer count"
        )
    value = value.strip()
    try:
        numeric = Decimal(value)
    except InvalidOperation as exc:
        raise COTTFFCombinedCsvParseError(
            f"row {row_number}: {field} must be a nonnegative integer count"
        ) from exc
    if (not numeric.is_finite() or numeric < 0
            or numeric != numeric.to_integral_value()):
        raise COTTFFCombinedCsvParseError(
            f"row {row_number}: {field} must be a nonnegative integer count"
        )
    return int(numeric)


def parse_tff_futures_and_options_combined_csv(
    payload: bytes,
    *,
    report_family: ReportFamily,
    position_scope: PositionScope,
) -> tuple[ParsedTFFFuturesAndOptionsCombinedCandidate, ...]:
    """Parse a complete PRE TFF Futures-and-Options Combined CSV.

    Reject other report families and Futures Only scope. Any malformed row
    rejects the complete artifact; partial rows are never returned. No values
    are inferred or normalized and no eligibility is granted.
    """
    if report_family is not ReportFamily.TFF:
        raise COTTFFCombinedCsvParseError(
            "report family does not match TFF schema"
        )
    if position_scope is not PositionScope.FUTURES_AND_OPTIONS_COMBINED:
        raise COTTFFCombinedCsvParseError(
            "position scope does not match TFF Futures and Options Combined schema"
        )
    if not isinstance(payload, bytes) or not payload:
        raise COTTFFCombinedCsvParseError("CSV payload must be non-empty bytes")

    try:
        decoded = payload.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise COTTFFCombinedCsvParseError(
            "CSV payload is not valid UTF-8"
        ) from exc

    reader = csv.DictReader(io.StringIO(decoded, newline=""))
    headers = reader.fieldnames
    if not headers:
        raise COTTFFCombinedCsvParseError("CSV header row is missing")
    if len(headers) != len(set(headers)):
        raise COTTFFCombinedCsvParseError("CSV contains duplicate column names")

    missing = (REQUIRED_COLUMNS | REQUIRED_POSITION_COLUMNS).difference(headers)
    if missing:
        raise COTTFFCombinedCsvParseError(
            "CSV schema is missing required identifier or TFF position columns: "
            + ", ".join(sorted(missing))
        )

    candidates = []
    seen_ids = set()
    for row_number, row in enumerate(reader, start=2):
        if None in row:
            raise COTTFFCombinedCsvParseError(
                f"row {row_number}: more values than header columns"
            )
        if any(value is None for value in row.values()):
            raise COTTFFCombinedCsvParseError(
                f"row {row_number}: fewer values than header columns"
            )

        record_id = _required_text(row, "id", row_number)
        if record_id in seen_ids:
            raise COTTFFCombinedCsvParseError(
                f"row {row_number}: duplicate source record id"
            )
        seen_ids.add(record_id)

        date_value = row.get("report_date_as_yyyy_mm_dd")
        if not isinstance(date_value, str) or not date_value.strip():
            raise COTTFFCombinedCsvParseError(
                f"row {row_number}: report date is required"
            )
        date_text = date_value.strip()
        try:
            if len(date_text) != 10:
                raise ValueError("date must contain exactly 10 characters")
            report_date = date.fromisoformat(date_text)
        except ValueError as exc:
            raise COTTFFCombinedCsvParseError(
                f"row {row_number}: report date is not ISO YYYY-MM-DD"
            ) from exc

        market_name = _required_text(row, "contract_market_name", row_number)
        contract_code = _required_text(
            row, "cftc_contract_market_code", row_number
        )
        if not contract_code.isdigit():
            raise COTTFFCombinedCsvParseError(
                f"row {row_number}: CFTC contract market code must be numeric text"
            )

        open_interest = _validate_count(row, "open_interest_all", row_number)
        for field in REQUIRED_POSITION_COLUMNS:
            _validate_count(row, field, row_number)

        candidates.append(ParsedTFFFuturesAndOptionsCombinedCandidate(
            schema_id=SCHEMA_ID,
            source_record_id=record_id,
            report_date=report_date,
            contract_market_name=market_name,
            contract_market_code=contract_code,
            open_interest=open_interest,
            raw_fields=tuple((key, row[key]) for key in headers),
        ))

    if not candidates:
        raise COTTFFCombinedCsvParseError("CSV contains no data rows")
    return tuple(candidates)
