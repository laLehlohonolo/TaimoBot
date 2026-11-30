from datetime import date
import unittest

from app.institutional_positioning.contracts import ReportFamily, PositionScope
from app.institutional_positioning.cot_legacy_futures_and_options_combined_csv_parser import (
    COTLegacyCsvParseError,
    DATASET_ID,
    REQUIRED_COLUMNS,
    REQUIRED_POSITION_COLUMNS,
    SCHEMA_ID,
    parse_legacy_futures_and_options_combined_csv,
)


HEADERS = [
    "id", "report_date_as_yyyy_mm_dd", "contract_market_name",
    "cftc_contract_market_code", "open_interest_all",
    "noncomm_positions_long_all", "noncomm_positions_short_all",
    "noncomm_postions_spread_all", "comm_positions_long_all",
    "comm_positions_short_all", "nonrept_positions_long_all",
    "nonrept_positions_short_all",
]


def csv_bytes(rows, headers=None):
    columns = headers or HEADERS
    lines = [",".join(columns)]
    lines.extend(",".join(row) for row in rows)
    return ("\n".join(lines) + "\n").encode("utf-8")


def valid_row(record_id="legacy-1", report_date="2026-11-17",
              code="088691", open_interest="12345"):
    return [
        record_id, report_date, "GOLD - COMMODITY EXCHANGE INC.",
        code, open_interest, "100", "90", "5", "80", "70", "40", "30",
    ]


class LegacyFuturesAndOptionsCombinedCsvParserTests(unittest.TestCase):
    def parse(self, payload):
        return parse_legacy_futures_and_options_combined_csv(
            payload,
            report_family=ReportFamily.LEGACY,
            position_scope=PositionScope.FUTURES_AND_OPTIONS_COMBINED,
        )

    def test_parses_legacy_candidate_without_eligibility(self):
        item = self.parse(csv_bytes([valid_row()]))[0]
        self.assertEqual(item.schema_id, SCHEMA_ID)
        self.assertEqual(item.source_record_id, "legacy-1")
        self.assertEqual(item.report_date, date(2026, 11, 17))
        self.assertEqual(item.contract_market_code, "088691")
        self.assertEqual(item.open_interest, 12345)
        self.assertFalse(item.analysis_eligible)
        self.assertFalse(item.backtest_eligible)
        self.assertFalse(item.execution_eligible)

    def test_preserves_all_legacy_cohort_values_as_raw_text(self):
        item = self.parse(csv_bytes([valid_row()]))[0]
        raw = dict(item.raw_fields)
        self.assertEqual(raw["noncomm_positions_long_all"], "100")
        self.assertEqual(raw["noncomm_positions_short_all"], "90")
        self.assertEqual(raw["noncomm_postions_spread_all"], "5")
        self.assertEqual(raw["comm_positions_long_all"], "80")
        self.assertEqual(raw["comm_positions_short_all"], "70")
        self.assertEqual(raw["nonrept_positions_long_all"], "40")
        self.assertEqual(raw["nonrept_positions_short_all"], "30")

    def test_accepts_utf8_bom(self):
        payload = b"\xef\xbb\xbf" + csv_bytes([valid_row()])
        self.assertEqual(self.parse(payload)[0].source_record_id, "legacy-1")

    def test_accepts_integral_decimal_and_preserves_original_text(self):
        row = valid_row()
        row[5] = "100.0"
        item = self.parse(csv_bytes([row]))[0]
        self.assertEqual(dict(item.raw_fields)["noncomm_positions_long_all"], "100.0")

    def test_rejects_invalid_counts_in_every_position_column(self):
        for field in REQUIRED_POSITION_COLUMNS:
            index = HEADERS.index(field)
            for bad in ("", "text", "-1", "1.5", "NaN", "Infinity"):
                row = valid_row()
                row[index] = bad
                with self.subTest(field=field, value=bad):
                    with self.assertRaisesRegex(
                        COTLegacyCsvParseError, "nonnegative integer count"
                    ):
                        self.parse(csv_bytes([row]))

    def test_rejects_wrong_report_family(self):
        with self.assertRaisesRegex(COTLegacyCsvParseError, "report family"):
            parse_legacy_futures_and_options_combined_csv(
                csv_bytes([valid_row()]),
                report_family=ReportFamily.DISAGGREGATED,
                position_scope=PositionScope.FUTURES_AND_OPTIONS_COMBINED,
            )

    def test_rejects_futures_only_scope(self):
        with self.assertRaisesRegex(COTLegacyCsvParseError, "position scope"):
            parse_legacy_futures_and_options_combined_csv(
                csv_bytes([valid_row()]),
                report_family=ReportFamily.LEGACY,
                position_scope=PositionScope.FUTURES_ONLY,
            )

    def test_rejects_empty_or_non_bytes_payload(self):
        for payload in (b"", None, "not bytes"):
            with self.subTest(payload=payload):
                with self.assertRaises(COTLegacyCsvParseError):
                    self.parse(payload)

    def test_rejects_invalid_utf8(self):
        with self.assertRaisesRegex(COTLegacyCsvParseError, "UTF-8"):
            self.parse(b"\xff\xfe")

    def test_rejects_missing_header(self):
        with self.assertRaisesRegex(COTLegacyCsvParseError, "header"):
            self.parse(b"\n")

    def test_rejects_missing_required_column(self):
        missing = "noncomm_postions_spread_all"
        headers = [name for name in HEADERS if name != missing]
        row = [value for name, value in zip(HEADERS, valid_row()) if name != missing]
        with self.assertRaisesRegex(
            COTLegacyCsvParseError, "missing required identifier or Legacy position columns"
        ):
            self.parse(csv_bytes([row], headers=headers))

    def test_required_schema_is_explicit(self):
        self.assertEqual(REQUIRED_COLUMNS, {
            "id", "report_date_as_yyyy_mm_dd", "contract_market_name",
            "cftc_contract_market_code", "open_interest_all",
        })
        self.assertEqual(len(REQUIRED_POSITION_COLUMNS), 7)
        self.assertEqual(DATASET_ID, "jun7-fc8e")

    def test_rejects_duplicate_headers(self):
        headers = HEADERS + ["id"]
        with self.assertRaisesRegex(COTLegacyCsvParseError, "duplicate column"):
            self.parse(csv_bytes([valid_row() + ["duplicate"]], headers=headers))

    def test_rejects_duplicate_record_ids(self):
        with self.assertRaisesRegex(COTLegacyCsvParseError, "duplicate source record"):
            self.parse(csv_bytes([valid_row(), valid_row()]))

    def test_rejects_invalid_dates(self):
        for bad in ("", "not-a-date", "17-11-2026",
                    "2026-11-17garbage", "2026-11-17T00:00:00Z"):
            with self.subTest(report_date=bad):
                with self.assertRaisesRegex(COTLegacyCsvParseError, "report date"):
                    self.parse(csv_bytes([valid_row(report_date=bad)]))

    def test_rejects_non_numeric_contract_code(self):
        with self.assertRaisesRegex(COTLegacyCsvParseError, "code must be numeric"):
            self.parse(csv_bytes([valid_row(code="GC")]))

    def test_rejects_invalid_open_interest(self):
        for bad in ("", "12.5", "text", "-1"):
            with self.subTest(open_interest=bad):
                with self.assertRaises(COTLegacyCsvParseError):
                    self.parse(csv_bytes([valid_row(open_interest=bad)]))

    def test_rejects_short_rows(self):
        with self.assertRaisesRegex(COTLegacyCsvParseError, "fewer values"):
            self.parse(csv_bytes([valid_row()[:-1]]))

    def test_rejects_long_rows(self):
        with self.assertRaisesRegex(COTLegacyCsvParseError, "more values"):
            self.parse(csv_bytes([valid_row() + ["extra"]]))

    def test_rejects_no_data_rows(self):
        with self.assertRaisesRegex(COTLegacyCsvParseError, "no data rows"):
            self.parse(csv_bytes([]))

    def test_rejects_blank_market_name(self):
        row = valid_row()
        row[2] = ""
        with self.assertRaisesRegex(COTLegacyCsvParseError, "contract_market_name"):
            self.parse(csv_bytes([row]))

    def test_preserves_multiple_rows_in_source_order(self):
        items = self.parse(csv_bytes([
            valid_row("first"), valid_row("second", code="088692")
        ]))
        self.assertEqual(
            [item.source_record_id for item in items], ["first", "second"]
        )


if __name__ == "__main__":
    unittest.main()
