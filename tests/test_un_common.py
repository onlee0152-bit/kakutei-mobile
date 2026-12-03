"""un_common.py の単体テスト（外部依存なし）。

実行: python3 -m unittest discover -s tests -v
"""
import hashlib
import os
import sys
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_common import dedupe_row_hashes, is_missing, make_row_hash, normalize_date, parse_yen  # noqa: E402


class ParseYenTest(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(parse_yen(1200), 1200)
        self.assertEqual(parse_yen("1200"), 1200)
        self.assertEqual(parse_yen(1200.6), 1201)

    def test_comma_and_currency(self):
        self.assertEqual(parse_yen("1,200"), 1200)
        self.assertEqual(parse_yen("¥1,200"), 1200)
        self.assertEqual(parse_yen("￥1,200"), 1200)
        self.assertEqual(parse_yen("1,200円"), 1200)

    def test_missing_values(self):
        self.assertEqual(parse_yen(None), 0)
        self.assertEqual(parse_yen(float("nan")), 0)
        self.assertEqual(parse_yen(""), 0)
        self.assertEqual(parse_yen("nan"), 0)
        self.assertEqual(parse_yen("-"), 0)
        self.assertEqual(parse_yen("abc"), 0)

    def test_negative(self):
        self.assertEqual(parse_yen("−1,500"), -1500)
        self.assertEqual(parse_yen("-1500"), -1500)


class NormalizeDateTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(normalize_date("2026-12-01"), "2026-12-01")
        self.assertEqual(normalize_date("2026/12/1"), "2026-12-01")
        self.assertEqual(normalize_date("2026.12.01"), "2026-12-01")
        self.assertEqual(normalize_date("2026年12月1日"), "2026-12-01")
        self.assertEqual(normalize_date("20261201"), "2026-12-01")
        self.assertEqual(normalize_date("2026-12-01T10:30:00Z"), "2026-12-01")

    def test_datetime(self):
        self.assertEqual(normalize_date(datetime(2026, 12, 1, 12, 0)), "2026-12-01")
        self.assertEqual(normalize_date(date(2026, 12, 1)), "2026-12-01")

    def test_missing_uses_default(self):
        today = datetime.now().strftime("%Y-%m-%d")
        self.assertEqual(normalize_date(None), today)
        self.assertEqual(normalize_date(float("nan")), today)
        self.assertEqual(normalize_date("", default=""), "")
        self.assertEqual(normalize_date(None, default=""), "")

    def test_invalid_returns_default(self):
        self.assertEqual(normalize_date("不明", default=""), "")


class RowHashTest(unittest.TestCase):
    def test_legacy_compatibility(self):
        # 既存 DB と同じキー式（変更すると再取込で全件重複するため固定）
        expected = hashlib.sha256("2026-12-01|出金|セブンイレブン|500".encode("utf-8")).hexdigest()
        self.assertEqual(make_row_hash("2026-12-01", "出金", "セブンイレブン", 500), expected)

    def test_normalizes_whitespace_and_case(self):
        a = make_row_hash("2026-12-01", "出金", "  Seven Eleven ", 500)
        b = make_row_hash("2026-12-01", "出金", "seven eleven", 500)
        self.assertEqual(a, b)

    def test_seq_changes_hash(self):
        base = make_row_hash("2026-12-01", "出金", "店", 500)
        second = make_row_hash("2026-12-01", "出金", "店", 500, seq=1)
        third = make_row_hash("2026-12-01", "出金", "店", 500, seq=2)
        self.assertNotEqual(base, second)
        self.assertNotEqual(second, third)


class DedupeRowHashesTest(unittest.TestCase):
    def test_second_duplicate_is_not_silently_lost(self):
        rows = [
            {"tx_date": "2026-12-01", "flow_type": "出金", "partner": "スタバ", "amount": 600},
            {"tx_date": "2026-12-01", "flow_type": "出金", "partner": "スタバ", "amount": 600},
            {"tx_date": "2026-12-01", "flow_type": "出金", "partner": "スタバ", "amount": 600},
            {"tx_date": "2026-12-01", "flow_type": "出金", "partner": "ローソン", "amount": 600},
        ]
        for row in rows:
            row["row_hash"] = make_row_hash(row["tx_date"], row["flow_type"], row["partner"], row["amount"])
        dedupe_row_hashes(rows)
        hashes = [row["row_hash"] for row in rows]
        self.assertEqual(len(set(hashes)), 4)
        # 1 件目は従来キーのまま（既存行と突き合わせできる）
        self.assertEqual(
            rows[0]["row_hash"], make_row_hash("2026-12-01", "出金", "スタバ", 600)
        )
        self.assertEqual(
            rows[1]["row_hash"], make_row_hash("2026-12-01", "出金", "スタバ", 600, seq=1)
        )

    def test_idempotent_for_unique_rows(self):
        rows = [
            {"tx_date": "2026-12-01", "flow_type": "出金", "partner": "A", "amount": 100},
            {"tx_date": "2026-12-02", "flow_type": "出金", "partner": "A", "amount": 100},
        ]
        for row in rows:
            row["row_hash"] = make_row_hash(row["tx_date"], row["flow_type"], row["partner"], row["amount"])
        before = [row["row_hash"] for row in rows]
        dedupe_row_hashes(rows)
        self.assertEqual(before, [row["row_hash"] for row in rows])

    def test_prefix_style_is_stable_on_reimport(self):
        def build():
            items = [
                {"tx_date": "2026-12-01", "flow_type": "出金", "partner": "店", "amount": 500},
                {"tx_date": "2026-12-01", "flow_type": "出金", "partner": "店", "amount": 500},
            ]
            for item in items:
                item["row_hash"] = make_row_hash(item["tx_date"], item["flow_type"], item["partner"], item["amount"])
            return [row["row_hash"] for row in dedupe_row_hashes(items)]

        self.assertEqual(build(), build())


class IsMissingTest(unittest.TestCase):
    def test_values(self):
        self.assertTrue(is_missing(None))
        self.assertTrue(is_missing(float("nan")))
        self.assertTrue(is_missing(""))
        self.assertTrue(is_missing(" None "))
        self.assertFalse(is_missing(0))
        self.assertFalse(is_missing("0"))
        self.assertFalse(is_missing("店名"))


if __name__ == "__main__":
    unittest.main()
