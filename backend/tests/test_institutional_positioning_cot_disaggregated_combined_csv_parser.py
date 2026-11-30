from datetime import date
import unittest

from app.institutional_positioning.contracts import ReportFamily, PositionScope
from app.institutional_positioning.cot_disaggregated_combined_csv_parser import (
    COTCombinedCsvParseError,
    REQUIRED_COLUMNS,
    REQUIRED_POSITION_COLUMNS,
    SCHEMA_ID,
    parse_disaggregated_combined_csv,
)


HEADERS = [
    "id", "report_date_as_yyyy_mm_dd", "contract_market_name",
    "cftc_contract_market_code", "open_interest_all",
    "prod_merc_positions_long", "prod_merc_positions_short",
    "swap_positions_long_all", "swap__positions_short_all",
    "swap__positions_spread_all", "m_money_positions_long_all",
    "m_money_positions_short_all", "m_money_positions_spread_all",
    "other_rept_positions_long_all", "other_rept_positions_short_all",
    "other_rept_positions_spread_all",
]


def csv_bytes(rows, headers=None):
    columns = headers or HEADERS
    lines = [",".join(columns)]
    lines.extend(",".join(row) for row in rows)
    return ("\n".join(lines) + "\n").encode("utf-8")


def valid_row(record_id="combined-1", report_date="2026-11-17",
              code="088691", open_interest="12345"):
    return [
        record_id, report_date, "GOLD - COMMODITY EXCHANGE INC.",
        code, open_interest, "100", "90", "80", "70", "5",
        "60", "50", "4", "40", "30", "3",
    ]


class DisaggregatedCombinedCsvParserTests(unittest.TestCase):
    def parse(self, payload):
        return parse_disaggregated_combined_csv(
            payload,
            report_family=ReportFamily.DISAGGREGATED,
            position_scope=PositionScope.FUTURES_AND_OPTIONS_COMBINED,
        )

    def test_parses_combined_candidate_without_eligibility(self):
        item = self.parse(csv_bytes([valid_row()]))[0]
        self.assertEqual(item.schema_id, SCHEMA_ID)
        self.assertEqual(item.source_record_id, "combined-1")
        self.assertEqual(item.report_date, date(2026, 11, 17))
        self.assertEqual(item.contract_market_code, "088691")
        self.assertEqual(item.open_interest, 12345)
        self.assertFalse(item.analysis_eligible)
        self.assertFalse(item.backtest_eligible)
        self.assertFalse(item.execution_eligible)

    def test_preserves_raw_position_fields_as_text(self):
        item = self.parse(csv_bytes([valid_row()]))[0]
        raw = dict(item.raw_fields)
        self.assertEqual(raw["prod_merc_positions_long"], "100")
        self.assertEqual(raw["prod_merc_positions_short"], "90")
        self.assertEqual(raw["swap__positions_spread_all"], "5")
        self.assertEqual(raw["m_money_positions_long_all"], "60")
        self.assertEqual(raw["other_rept_positions_short_all"], "30")

    def test_accepts_integral_decimal_count_text_without_normalizing_raw_value(self):
        row = valid_row()
        row[5] = "100.0"
        item = self.parse(csv_bytes([row]))[0]
        self.assertEqual(dict(item.raw_fields)["prod_merc_positions_long"], "100.0")

    def test_rejects_invalid_cohort_count_values_in_every_required_field(self):
        for field in REQUIRED_POSITION_COLUMNS:
            index = HEADERS.index(field)
            for bad_value in ("", "not-a-number", "-1", "1.5", "NaN", "Infinity"):
                row = valid_row()
                row[index] = bad_value
                with self.subTest(field=field, value=bad_value):
                    with self.assertRaisesRegex(
                        COTCombinedCsvParseError, "nonnegative integer count"
                    ):
                        self.parse(csv_bytes([row]))

    def test_rejects_non_disaggregated_family(self):
        with self.assertRaisesRegex(COTCombinedCsvParseError, "report family"):
            parse_disaggregated_combined_csv(
                csv_bytes([valid_row()]),
                report_family=ReportFamily.TFF,
                position_scope=PositionScope.FUTURES_AND_OPTIONS_COMBINED,
            )

    def test_rejects_futures_only_scope(self):
        with self.assertRaisesRegex(COTCombinedCsvParseError, "position scope"):
            parse_disaggregated_combined_csv(
                csv_bytes([valid_row()]),
                report_family=ReportFamily.DISAGGREGATED,
                position_scope=PositionScope.FUTURES_ONLY,
            )

    def test_rejects_empty_or_non_bytes_payload(self):
        for payload in (b"", None, "not bytes"):
            with self.subTest(payload=payload):
                with self.assertRaises(COTCombinedCsvParseError):
                    self.parse(payload)

    def test_rejects_invalid_utf8(self):
        with self.assertRaisesRegex(COTCombinedCsvParseError, "UTF-8"):
            self.parse(b"\xff\xfe")

    def test_rejects_missing_header(self):
        with self.assertRaisesRegex(COTCombinedCsvParseError, "header"):
            self.parse(b"\n")

    def test_rejects_missing_required_column(self):
        headers = [name for name in HEADERS if name != "open_interest_all"]
        row = ["combined-1", "2026-11-17", "Gold", "088691", "100", "90"]
        with self.assertRaisesRegex(COTCombinedCsvParseError, "missing required identifier or cohort-position columns"):
            self.parse(csv_bytes([row], headers=headers))

    def test_required_columns_are_explicit(self):
        self.assertEqual(REQUIRED_COLUMNS, {
            "id", "report_date_as_yyyy_mm_dd", "contract_market_name",
            "cftc_contract_market_code", "open_interest_all",
        })
        self.assertEqual(len(REQUIRED_POSITION_COLUMNS), 11)

    def test_rejects_missing_cohort_position_column(self):
        missing_column = "m_money_positions_spread_all"
        headers = [name for name in HEADERS if name != missing_column]
        row = [value for name, value in zip(HEADERS, valid_row())
               if name != missing_column]
        with self.assertRaisesRegex(
            COTCombinedCsvParseError, "cohort-position columns"
        ):
            self.parse(csv_bytes([row], headers=headers))

    def test_rejects_duplicate_headers(self):
        headers = HEADERS + ["id"]
        with self.assertRaisesRegex(COTCombinedCsvParseError, "duplicate column"):
            self.parse(csv_bytes([valid_row() + ["duplicate"]], headers=headers))

    def test_rejects_duplicate_record_ids(self):
        with self.assertRaisesRegex(COTCombinedCsvParseError, "duplicate source record"):
            self.parse(csv_bytes([valid_row(), valid_row()]))

    def test_rejects_invalid_dates(self):
        for bad_date in ("", "not-a-date", "17-11-2026",
                         "2026-11-17garbage", "2026-11-17T00:00:00Z"):
            with self.subTest(report_date=bad_date):
                with self.assertRaisesRegex(COTCombinedCsvParseError, "report date"):
                    self.parse(csv_bytes([valid_row(report_date=bad_date)]))

    def test_rejects_non_numeric_contract_code(self):
        with self.assertRaisesRegex(COTCombinedCsvParseError, "code must be numeric"):
            self.parse(csv_bytes([valid_row(code="GC")]))

    def test_rejects_invalid_or_negative_open_interest(self):
        for value in ("", "12.5", "unknown", "-1"):
            with self.subTest(open_interest=value):
                with self.assertRaises(COTCombinedCsvParseError):
                    self.parse(csv_bytes([valid_row(open_interest=value)]))

    def test_rejects_short_rows(self):
        with self.assertRaisesRegex(COTCombinedCsvParseError, "fewer values"):
            self.parse(csv_bytes([valid_row()[:-1]]))

    def test_rejects_long_rows(self):
        with self.assertRaisesRegex(COTCombinedCsvParseError, "more values"):
            self.parse(csv_bytes([valid_row() + ["extra"]]))

    def test_rejects_no_data_rows(self):
        with self.assertRaisesRegex(COTCombinedCsvParseError, "no data rows"):
            self.parse(csv_bytes([]))

    def test_rejects_blank_market_name(self):
        row = valid_row()
        row[2] = ""
        with self.assertRaisesRegex(COTCombinedCsvParseError, "contract_market_name"):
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
