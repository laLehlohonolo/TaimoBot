from datetime import date
import unittest

from app.institutional_positioning.contracts import ReportFamily, PositionScope
from app.institutional_positioning.cot_tff_futures_and_options_combined_csv_parser import (
    COTTFFCombinedCsvParseError,
    DATASET_ID,
    REQUIRED_COLUMNS,
    REQUIRED_POSITION_COLUMNS,
    SCHEMA_ID,
    parse_tff_futures_and_options_combined_csv,
)


HEADERS = [
    "id",
    "report_date_as_yyyy_mm_dd",
    "contract_market_name",
    "cftc_contract_market_code",
    "open_interest_all",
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
]


def csv_bytes(rows, headers=None):
    columns = headers or HEADERS
    lines = [",".join(columns)]
    lines.extend(",".join(row) for row in rows)
    return ("\n".join(lines) + "\n").encode("utf-8")


def valid_row(record_id="tff-combined-1", report_date="2026-11-17",
              code="020601", open_interest="12345"):
    values = [str(200 + index) for index in range(len(REQUIRED_POSITION_COLUMNS))]
    return [
        record_id, report_date, "U.S. TREASURY BONDS - CHICAGO BOARD OF TRADE",
        code, open_interest, *values,
    ]


class TFFFuturesAndOptionsCombinedCsvParserTests(unittest.TestCase):
    def parse(self, payload):
        return parse_tff_futures_and_options_combined_csv(
            payload,
            report_family=ReportFamily.TFF,
            position_scope=PositionScope.FUTURES_AND_OPTIONS_COMBINED,
        )

    def test_parses_combined_candidate_without_eligibility(self):
        item = self.parse(csv_bytes([valid_row()]))[0]
        self.assertEqual(item.schema_id, SCHEMA_ID)
        self.assertEqual(item.source_record_id, "tff-combined-1")
        self.assertEqual(item.report_date, date(2026, 11, 17))
        self.assertEqual(item.contract_market_code, "020601")
        self.assertEqual(item.open_interest, 12345)
        self.assertFalse(item.analysis_eligible)
        self.assertFalse(item.backtest_eligible)
        self.assertFalse(item.execution_eligible)

    def test_preserves_all_tff_cohort_and_total_fields_as_raw_text(self):
        item = self.parse(csv_bytes([valid_row()]))[0]
        raw = dict(item.raw_fields)
        self.assertEqual(
            len([field for field in raw if field in REQUIRED_POSITION_COLUMNS]), 16
        )
        for field in REQUIRED_POSITION_COLUMNS:
            self.assertTrue(raw[field].isdigit(), field)

    def test_accepts_utf8_bom(self):
        payload = b"\xef\xbb\xbf" + csv_bytes([valid_row()])
        self.assertEqual(self.parse(payload)[0].source_record_id, "tff-combined-1")

    def test_accepts_integral_decimal_and_preserves_original_text(self):
        row = valid_row()
        row[5] = "200.0"
        item = self.parse(csv_bytes([row]))[0]
        self.assertEqual(dict(item.raw_fields)[HEADERS[5]], "200.0")

    def test_rejects_invalid_counts_in_every_position_column(self):
        for field in REQUIRED_POSITION_COLUMNS:
            index = HEADERS.index(field)
            for bad in ("", "text", "-1", "1.5", "NaN", "Infinity"):
                row = valid_row()
                row[index] = bad
                with self.subTest(field=field, value=bad):
                    with self.assertRaisesRegex(
                        COTTFFCombinedCsvParseError, "nonnegative integer count"
                    ):
                        self.parse(csv_bytes([row]))

    def test_rejects_wrong_report_family(self):
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "report family"):
            parse_tff_futures_and_options_combined_csv(
                csv_bytes([valid_row()]),
                report_family=ReportFamily.LEGACY,
                position_scope=PositionScope.FUTURES_AND_OPTIONS_COMBINED,
            )

    def test_rejects_futures_only_scope(self):
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "position scope"):
            parse_tff_futures_and_options_combined_csv(
                csv_bytes([valid_row()]),
                report_family=ReportFamily.TFF,
                position_scope=PositionScope.FUTURES_ONLY,
            )

    def test_rejects_empty_or_non_bytes_payload(self):
        for payload in (b"", None, "not bytes"):
            with self.subTest(payload=payload):
                with self.assertRaises(COTTFFCombinedCsvParseError):
                    self.parse(payload)

    def test_rejects_invalid_utf8(self):
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "UTF-8"):
            self.parse(b"\xff\xfe")

    def test_rejects_missing_header(self):
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "header"):
            self.parse(b"\n")

    def test_rejects_missing_required_position_column(self):
        missing = "asset_mgr_positions_spread"
        headers = [name for name in HEADERS if name != missing]
        row = [value for name, value in zip(HEADERS, valid_row()) if name != missing]
        with self.assertRaisesRegex(
            COTTFFCombinedCsvParseError,
            "missing required identifier or TFF position columns",
        ):
            self.parse(csv_bytes([row], headers=headers))

    def test_required_schema_is_explicit(self):
        self.assertEqual(REQUIRED_COLUMNS, {
            "id", "report_date_as_yyyy_mm_dd", "contract_market_name",
            "cftc_contract_market_code", "open_interest_all",
        })
        self.assertEqual(len(REQUIRED_POSITION_COLUMNS), 16)
        self.assertEqual(DATASET_ID, "yw9f-hn96")

    def test_rejects_duplicate_headers(self):
        headers = HEADERS + ["id"]
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "duplicate column"):
            self.parse(csv_bytes([valid_row() + ["duplicate"]], headers=headers))

    def test_rejects_duplicate_record_ids(self):
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "duplicate source record"):
            self.parse(csv_bytes([valid_row(), valid_row()]))

    def test_rejects_invalid_dates(self):
        for bad in ("", "not-a-date", "17-11-2026",
                    "2026-11-17garbage", "2026-11-17T00:00:00Z"):
            with self.subTest(report_date=bad):
                with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "report date"):
                    self.parse(csv_bytes([valid_row(report_date=bad)]))

    def test_rejects_non_numeric_contract_code(self):
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "code must be numeric"):
            self.parse(csv_bytes([valid_row(code="UST")]))

    def test_rejects_invalid_open_interest(self):
        for bad in ("", "12.5", "text", "-1"):
            with self.subTest(open_interest=bad):
                with self.assertRaises(COTTFFCombinedCsvParseError):
                    self.parse(csv_bytes([valid_row(open_interest=bad)]))

    def test_rejects_short_rows(self):
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "fewer values"):
            self.parse(csv_bytes([valid_row()[:-1]]))

    def test_rejects_long_rows(self):
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "more values"):
            self.parse(csv_bytes([valid_row() + ["extra"]]))

    def test_rejects_no_data_rows(self):
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "no data rows"):
            self.parse(csv_bytes([]))

    def test_rejects_blank_market_name(self):
        row = valid_row()
        row[2] = ""
        with self.assertRaisesRegex(COTTFFCombinedCsvParseError, "contract_market_name"):
            self.parse(csv_bytes([row]))

    def test_preserves_multiple_rows_in_source_order(self):
        items = self.parse(csv_bytes([
            valid_row("first"), valid_row("second", code="020602")
        ]))
        self.assertEqual(
            [item.source_record_id for item in items], ["first", "second"]
        )


if __name__ == "__main__":
    unittest.main()
