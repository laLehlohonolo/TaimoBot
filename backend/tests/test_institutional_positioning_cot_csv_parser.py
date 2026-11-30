from datetime import date

import pytest

from app.institutional_positioning.contracts import ReportFamily, PositionScope
from app.institutional_positioning.cot_csv_parser import (
    COTCsvParseError,
    REQUIRED_COLUMNS,
    SCHEMA_ID,
    parse_disaggregated_futures_only_csv,
)


HEADERS = [
    "id",
    "report_date_as_yyyy_mm_dd",
    "contract_market_name",
    "cftc_contract_market_code",
    "open_interest_all",
    "prod_merc_positions_long",
]


def csv_bytes(rows, headers=None):
    columns = headers or HEADERS
    lines = [",".join(columns)]
    lines.extend(",".join(row) for row in rows)
    return ("\n".join(lines) + "\n").encode("utf-8")


def parse(payload):
    return parse_disaggregated_futures_only_csv(
        payload,
        report_family=ReportFamily.DISAGGREGATED,
        position_scope=PositionScope.FUTURES_ONLY,
    )


def valid_row(record_id="row-1", report_date="2026-11-17", code="088691",
              open_interest="12345"):
    return [record_id, report_date, "GOLD - COMMODITY EXCHANGE INC.", code, open_interest, "10"]


def test_parses_disaggregated_futures_only_candidate_without_granting_eligibility():
    result = parse(csv_bytes([valid_row()]))
    assert len(result) == 1
    item = result[0]
    assert item.schema_id == SCHEMA_ID
    assert item.source_record_id == "row-1"
    assert item.report_date == date(2026, 11, 17)
    assert item.contract_market_code == "088691"
    assert item.open_interest == 12345
    assert item.analysis_eligible is False
    assert item.backtest_eligible is False
    assert item.execution_eligible is False


def test_preserves_every_source_field_as_original_text():
    item = parse(csv_bytes([valid_row()]))[0]
    assert dict(item.raw_fields)["prod_merc_positions_long"] == "10"
    assert dict(item.raw_fields)["open_interest_all"] == "12345"


def test_accepts_utf8_bom():
    payload = b"\xef\xbb\xbf" + csv_bytes([valid_row()])
    assert parse(payload)[0].source_record_id == "row-1"


def test_rejects_wrong_report_family():
    with pytest.raises(COTCsvParseError, match="report family"):
        parse_disaggregated_futures_only_csv(
            csv_bytes([valid_row()]),
            report_family=ReportFamily.LEGACY,
            position_scope=PositionScope.FUTURES_ONLY,
        )


def test_rejects_combined_scope():
    with pytest.raises(COTCsvParseError, match="position scope"):
        parse_disaggregated_futures_only_csv(
            csv_bytes([valid_row()]),
            report_family=ReportFamily.DISAGGREGATED,
            position_scope=PositionScope.FUTURES_AND_OPTIONS_COMBINED,
        )


@pytest.mark.parametrize("payload", [b"", None, "id,report_date"])
def test_rejects_empty_or_non_bytes_payload(payload):
    with pytest.raises(COTCsvParseError):
        parse(payload)


def test_rejects_invalid_utf8():
    with pytest.raises(COTCsvParseError, match="UTF-8"):
        parse(b"\xff\xfe")


def test_rejects_missing_header():
    with pytest.raises(COTCsvParseError, match="header"):
        parse(b"\n")


def test_rejects_missing_required_column():
    headers = [name for name in HEADERS if name != "open_interest_all"]
    row = ["row-1", "2026-11-17", "Gold", "088691", "10"]
    with pytest.raises(COTCsvParseError, match="missing required columns"):
        parse(csv_bytes([row], headers=headers))


def test_required_columns_are_explicit_and_minimal():
    assert REQUIRED_COLUMNS == {
        "id", "report_date_as_yyyy_mm_dd", "contract_market_name",
        "cftc_contract_market_code", "open_interest_all",
    }


def test_rejects_duplicate_headers():
    headers = HEADERS + ["id"]
    row = valid_row() + ["row-1"]
    with pytest.raises(COTCsvParseError, match="duplicate column"):
        parse(csv_bytes([row], headers=headers))


def test_rejects_duplicate_source_record_ids():
    with pytest.raises(COTCsvParseError, match="duplicate source record"):
        parse(csv_bytes([valid_row(), valid_row()]))


@pytest.mark.parametrize("bad_date", ["", "not-a-date", "17-11-2026"])
def test_rejects_invalid_report_date(bad_date):
    with pytest.raises(COTCsvParseError, match="report date"):
        parse(csv_bytes([valid_row(report_date=bad_date)]))


def test_rejects_non_numeric_contract_market_code():
    with pytest.raises(COTCsvParseError, match="code must be numeric"):
        parse(csv_bytes([valid_row(code="GC")]))


@pytest.mark.parametrize("bad_open_interest", ["", "12.5", "unknown", "-1"])
def test_rejects_invalid_or_negative_open_interest(bad_open_interest):
    with pytest.raises(COTCsvParseError):
        parse(csv_bytes([valid_row(open_interest=bad_open_interest)]))


def test_rejects_row_with_missing_field_value():
    with pytest.raises(COTCsvParseError, match="fewer values"):
        parse(b"id,report_date_as_yyyy_mm_dd,contract_market_name,cftc_contract_market_code,open_interest_all\nrow-1,2026-11-17,Gold,088691\n")


def test_rejects_row_with_extra_field_value():
    with pytest.raises(COTCsvParseError, match="more values"):
        parse(csv_bytes([valid_row() + ["unexpected"]]))


def test_rejects_empty_data_file():
    with pytest.raises(COTCsvParseError, match="no data rows"):
        parse(csv_bytes([]))


def test_rejects_blank_required_market_name():
    with pytest.raises(COTCsvParseError, match="contract_market_name"):
        parse(csv_bytes([["row-1", "2026-11-17", "", "088691", "10", "10"]]))


def test_multiple_valid_rows_keep_source_order():
    result = parse(csv_bytes([valid_row("a"), valid_row("b", code="088692")]))
    assert [item.source_record_id for item in result] == ["a", "b"]
