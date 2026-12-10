"""un_common.build_detail_csv の単体テスト（外部依存なし）。

明細CSVが Excel の1枚目「経費明細一覧」と同じ列・BOM付きで
出ることだけを確かめる（Streamlit は呼ばない）。

実行: python3 -m unittest discover -s tests -v
"""
import csv
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_common import DETAIL_CSV_COLUMNS, build_detail_csv  # noqa: E402

RECORD = {
    "日付": "2026-12-01",
    "取引先・店名": "セブンイレブン",
    "勘定科目": "消耗品費",
    "税込金額": 1200,
    "税率(%)": 10,
    "消費税額": 109,
    "インボイス番号": "T1234567890123",
    "支払方法": "現金",
    "摘要・品目": "文房具",
    "画像ファイル名": "20261201_001.jpg",
    "要確認": False,
}


def _rows(data: bytes):
    text = data.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


class BuildDetailCsvTest(unittest.TestCase):
    def test_has_utf8_bom(self):
        data = build_detail_csv([RECORD])
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))

    def test_header_matches_excel_first_sheet_columns(self):
        rows = _rows(build_detail_csv([RECORD]))
        self.assertEqual(rows[0], DETAIL_CSV_COLUMNS)
        self.assertEqual(
            rows[0],
            [
                "日付", "取引先・店名", "勘定科目", "税込金額", "税率(%)",
                "消費税額", "インボイス番号", "支払方法", "摘要・品目",
                "画像ファイル名",
            ],
        )

    def test_row_values_follow_columns(self):
        rows = _rows(build_detail_csv([RECORD]))
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            rows[1],
            [
                "2026-12-01", "セブンイレブン", "消耗品費", "1200", "10",
                "109", "T1234567890123", "現金", "文房具",
                "20261201_001.jpg",
            ],
        )

    def test_missing_fields_become_empty_and_amount_zero(self):
        rows = _rows(build_detail_csv([{"日付": "2026-12-02"}]))
        self.assertEqual(rows[1][0], "2026-12-02")
        self.assertEqual(rows[1][1], "")
        self.assertEqual(rows[1][3], "0")

    def test_amount_is_coerced_to_int(self):
        rows = _rows(build_detail_csv([{"税込金額": "2500"}, {"税込金額": None}]))
        self.assertEqual(rows[1][3], "2500")
        self.assertEqual(rows[2][3], "0")

    def test_empty_records_header_only(self):
        rows = _rows(build_detail_csv([]))
        self.assertEqual(rows, [DETAIL_CSV_COLUMNS])


if __name__ == "__main__":
    unittest.main()
