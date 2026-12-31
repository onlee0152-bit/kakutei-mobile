"""外税の内訳とレジ袋でも、8% と 10% を行に分ける。

2027-01-01 ONLEE「소비세믄 나누어 주고 10%는 5엔 봉투가 섞여 있아.
이런 경우가 적지않아 나누어 주는 게 좋아」。
外税 8%（対象 3,976・税 318）と内税 10% の袋 5 円で合計 4,299 の伝票。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from un_receipt import (  # noqa: E402
    build_journal_csv,
    receipt_prompt,
    receipt_to_record,
    split_receipt,
)

LINES = [
    {"tax_rate": 8, "amount": 3976, "tax_amount": 318, "summary": "食料品"},
    {"tax_rate": 10, "amount": 5, "tax_amount": 0, "summary": "レジ袋"},
]


def _receipt(lines=LINES, **more):
    return {
        "date": "2026-12-27", "store": "テスト商店", "category": "消耗品費",
        "amount": 4299, "tax_rate": 8, "tax_amount": 318, "summary": "食料品と袋",
        "tax_breakdown": [dict(line) for line in lines], **more,
    }


def _rows(parsed):
    records = [receipt_to_record(part) for part in split_receipt(parsed)]
    return [(r["税率(%)"], r["税込金額"], r["消費税額"]) for r in records]


class TaxExcludedSplitTests(unittest.TestCase):
    def test_amounts_without_tax_are_completed(self):
        self.assertEqual(_rows(_receipt()), [(10, 5, 0), (8, 4294, 318)])

    def test_the_return_slip_becomes_two_negative_rows(self):
        slip = _receipt(is_refund=True, amount=-4299, tax_amount=-318)
        self.assertEqual(_rows(slip), [(10, -5, 0), (8, -4294, -318)])

    def test_a_bag_read_as_zero_gets_the_rest(self):
        for first in (3976, 4294):
            lines = [{"tax_rate": 8, "amount": first, "tax_amount": 318},
                     {"tax_rate": 10, "amount": 0, "tax_amount": 0}]
            self.assertEqual(_rows(_receipt(lines)), [(10, 5, 0), (8, 4294, 318)])

    def test_amounts_that_cannot_add_up_stay_one_row(self):
        lines = [{"tax_rate": 8, "amount": 3000, "tax_amount": 240},
                 {"tax_rate": 10, "amount": 5, "tax_amount": 0}]
        self.assertEqual(_rows(_receipt(lines)), [(-1, 4299, 318)])

    def test_journal_csv_keeps_each_rate(self):
        records = [receipt_to_record(part) for part in split_receipt(_receipt())]
        for key in ("freee", "mf", "yayoi"):
            text = build_journal_csv(records, key).decode("cp932")
            rows = [line for line in text.splitlines() if "テスト商店" in line]
            self.assertEqual(len(rows), 2, key)
            self.assertTrue(any("10%" in row for row in rows), key)
            self.assertTrue(any("8%" in row for row in rows), key)

    def test_the_model_is_told_about_the_bag(self):
        self.assertIn("レジ袋", receipt_prompt())


if __name__ == "__main__":
    unittest.main()
