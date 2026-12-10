"""un_common.build_summary_csv の単体テスト（外部依存なし）。

勘定科目別集計CSVが Excel の2枚目「勘定科目別集計」と同じ列・集計
（科目ごとの合計、金額の大きい順）・BOM付きで出ることを確かめる。

実行: python3 -m unittest discover -s tests -v
"""
import csv
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_common import SUMMARY_CSV_COLUMNS, build_summary_csv  # noqa: E402


def _rows(data: bytes):
    text = data.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


class BuildSummaryCsvTest(unittest.TestCase):
    def test_has_utf8_bom(self):
        data = build_summary_csv([{"勘定科目": "消耗品費", "税込金額": 100}])
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))

    def test_header_matches_excel_second_sheet_columns(self):
        rows = _rows(build_summary_csv([]))
        self.assertEqual(rows, [SUMMARY_CSV_COLUMNS])
        self.assertEqual(rows[0], ["勘定科目", "税込金額"])

    def test_totals_grouped_and_sorted_desc(self):
        records = [
            {"勘定科目": "消耗品費", "税込金額": 1200},
            {"勘定科目": "交通費", "税込金額": 5000},
            {"勘定科目": "消耗品費", "税込金額": 800},
            {"勘定科目": "会議費", "税込金額": 3000},
        ]
        rows = _rows(build_summary_csv(records))
        self.assertEqual(
            rows[1:],
            [
                ["交通費", "5000"],
                ["会議費", "3000"],
                ["消耗品費", "2000"],
            ],
        )

    def test_amount_is_coerced_to_int_and_bad_values_are_zero(self):
        records = [
            {"勘定科目": "消耗品費", "税込金額": "2500"},
            {"勘定科目": "消耗品費", "税込金額": None},
            {"勘定科目": "消耗品費", "税込金額": "abc"},
        ]
        rows = _rows(build_summary_csv(records))
        self.assertEqual(rows[1], ["消耗品費", "2500"])

    def test_empty_records_header_only(self):
        rows = _rows(build_summary_csv([]))
        self.assertEqual(rows, [SUMMARY_CSV_COLUMNS])


if __name__ == "__main__":
    unittest.main()
