from datetime import date
import unittest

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


def valid_row(record_id="row-1", report_date="2026-11-17", code="088691",
              open_interest="12345"):
    return [record_id, report_date, "GOLD - COMMODITY EXCHANGE INC.", code, open_interest, "10"]


class COTCsvParserTests(unittest.TestCase):
    def parse(self, payload):
        return parse_disaggregated_futures_only_csv(
            payload,
            report_family=ReportFamily.DISAGGREGATED,
            position_scope=PositionScope.FUTURES_ONLY,
        )

    def test_parses_candidate_without_granting_eligibility(self):
        result = self.parse(csv_bytes([valid_row()]))
        self.assertEqual(len(result), 1)
        item = result[0]
        self.assertEqual(item.schema_id, SCHEMA_ID)
        self.assertEqual(item.source_record_id, "row-1")
        self.assertEqual(item.report_date, date(2026, 11, 17))
        self.assertEqual(item.contract_market_code, "088691")
        self.assertEqual(item.open_interest, 12345)
        self.assertFalse(item.analysis_eligible)
        self.assertFalse(item.backtest_eligible)
        self.assertFalse(item.execution_eligible)

    def test_preserves_source_fields_as_original_text(self):
        item = self.parse(csv_bytes([valid_row()]))[0]
        self.assertEqual(dict(item.raw_fields)["prod_merc_positions_long"], "10")
        self.assertEqual(dict(item.raw_fields)["open_interest_all"], "12345")

    def test_accepts_utf8_bom(self):
        payload = b"\xef\xbb\xbf" + csv_bytes([valid_row()])
        self.assertEqual(self.parse(payload)[0].source_record_id, "row-1")

    def test_rejects_wrong_report_family(self):
        with self.assertRaisesRegex(COTCsvParseError, "report family"):
            parse_disaggregated_futures_only_csv(
                csv_bytes([valid_row()]),
                report_family=ReportFamily.LEGACY,
                position_scope=PositionScope.FUTURES_ONLY,
            )

    def test_rejects_combined_scope(self):
        with self.assertRaisesRegex(COTCsvParseError, "position scope"):
            parse_disaggregated_futures_only_csv(
                csv_bytes([valid_row()]),
                report_family=ReportFamily.DISAGGREGATED,
                position_scope=PositionScope.FUTURES_AND_OPTIONS_COMBINED,
            )

    def test_rejects_empty_or_non_bytes_payload(self):
        for payload in (b"", None, "id,report_date"):
            with self.subTest(payload=payload):
                with self.assertRaises(COTCsvParseError):
                    self.parse(payload)

    def test_rejects_invalid_utf8(self):
        with self.assertRaisesRegex(COTCsvParseError, "UTF-8"):
            self.parse(b"\xff\xfe")

    def test_rejects_missing_header(self):
        with self.assertRaisesRegex(COTCsvParseError, "header"):
            self.parse(b"\n")

    def test_rejects_missing_required_column(self):
        headers = [name for name in HEADERS if name != "open_interest_all"]
        row = ["row-1", "2026-11-17", "Gold", "088691", "10"]
        with self.assertRaisesRegex(COTCsvParseError, "missing required columns"):
            self.parse(csv_bytes([row], headers=headers))

    def test_required_columns_are_explicit_and_minimal(self):
        self.assertEqual(REQUIRED_COLUMNS, {
            "id", "report_date_as_yyyy_mm_dd", "contract_market_name",
            "cftc_contract_market_code", "open_interest_all",
        })

    def test_rejects_duplicate_headers(self):
        headers = HEADERS + ["id"]
        row = valid_row() + ["row-1"]
        with self.assertRaisesRegex(COTCsvParseError, "duplicate column"):
            self.parse(csv_bytes([row], headers=headers))

    def test_rejects_duplicate_source_record_ids(self):
        with self.assertRaisesRegex(COTCsvParseError, "duplicate source record"):
            self.parse(csv_bytes([valid_row(), valid_row()]))

    def test_rejects_invalid_report_dates(self):
        for bad_date in ("", "not-a-date", "17-11-2026", "2026-11-17garbage", "2026-11-17T00:00:00Z"):
            with self.subTest(report_date=bad_date):
                with self.assertRaisesRegex(COTCsvParseError, "report date"):
                    self.parse(csv_bytes([valid_row(report_date=bad_date)]))

    def test_rejects_non_numeric_contract_market_code(self):
        with self.assertRaisesRegex(COTCsvParseError, "code must be numeric"):
            self.parse(csv_bytes([valid_row(code="GC")]))

    def test_rejects_invalid_or_negative_open_interest(self):
        for bad_value in ("", "12.5", "unknown", "-1"):
            with self.subTest(open_interest=bad_value):
                with self.assertRaises(COTCsvParseError):
                    self.parse(csv_bytes([valid_row(open_interest=bad_value)]))

    def test_rejects_row_with_missing_field_value(self):
        payload = (
            b"id,report_date_as_yyyy_mm_dd,contract_market_name,"
            b"cftc_contract_market_code,open_interest_all\n"
            b"row-1,2026-11-17,Gold,088691\n"
        )
        with self.assertRaisesRegex(COTCsvParseError, "fewer values"):
            self.parse(payload)

    def test_rejects_row_with_extra_field_value(self):
        with self.assertRaisesRegex(COTCsvParseError, "more values"):
            self.parse(csv_bytes([valid_row() + ["unexpected"]]))

    def test_rejects_empty_data_file(self):
        with self.assertRaisesRegex(COTCsvParseError, "no data rows"):
            self.parse(csv_bytes([]))

    def test_rejects_blank_required_market_name(self):
        row = ["row-1", "2026-11-17", "", "088691", "10", "10"]
        with self.assertRaisesRegex(COTCsvParseError, "contract_market_name"):
            self.parse(csv_bytes([row]))

    def test_multiple_valid_rows_keep_source_order(self):
        result = self.parse(csv_bytes([
            valid_row("a"), valid_row("b", code="088692")
        ]))
        self.assertEqual([item.source_record_id for item in result], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
