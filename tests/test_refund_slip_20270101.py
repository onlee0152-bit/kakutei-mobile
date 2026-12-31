"""返品の伝票（レジマイナス）はマイナスで記録する。

2027-01-01 ONLEE「숫자에도 - 붙어있고. 그런데 둘 다 + 레시트로 잡혔어」「반품」。
「合計 -4,299」のほかに、符号の無い「返金額 ¥4,299」がある伝票。
金額は実物の伝票の形を写し、店名などは架空のものにしている。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from un_receipt import (  # noqa: E402
    inclusive_tax_amount,
    normalize_receipt,
    receipt_prompt,
    receipt_schema,
    receipt_to_record,
    split_receipt,
)


def _slip(**more):
    return {
        "date": "2026-12-27", "store": "テスト商店", "category": "消耗品費",
        "amount": 4299, "tax_rate": -1, "tax_amount": 318, "summary": "食料品の返品", **more,
    }


class RefundSlipTests(unittest.TestCase):
    def test_unsigned_refund_amount_becomes_negative(self):
        record = receipt_to_record(_slip(is_refund=True))
        self.assertEqual((record["税込金額"], record["消費税額"]), (-4299, -318))

    def test_negative_total_is_a_refund_even_without_the_flag(self):
        item = normalize_receipt(_slip(amount=-4299, tax_amount=-318))
        self.assertEqual((item["amount"], item["tax_amount"]), (-4299, -318))

    def test_a_purchase_is_unchanged(self):
        item = normalize_receipt(_slip(is_refund=False, amount=1760, tax_rate=10, tax_amount=0))
        self.assertEqual((item["amount"], item["tax_amount"]), (1760, 160))

    def test_mixed_rates_split_into_negative_rows(self):
        slip = _slip(
            is_refund=True,
            amount=-4299,
            tax_breakdown=[
                {"tax_rate": 8, "amount": -4294, "tax_amount": -318},
                {"tax_rate": 10, "amount": 5, "tax_amount": 0},
            ],
        )
        rows = [receipt_to_record(part) for part in split_receipt(slip)]
        self.assertEqual([(r["税率(%)"], r["税込金額"]) for r in rows], [(10, -5), (8, -4294)])
        self.assertEqual(sum(r["消費税額"] for r in rows), -318)

    def test_a_split_that_does_not_add_up_stays_one_negative_row(self):
        slip = _slip(
            is_refund=True,
            tax_breakdown=[{"tax_rate": 8, "amount": 3976}, {"tax_rate": 10, "amount": 5}],
        )
        rows = [receipt_to_record(part) for part in split_receipt(slip)]
        self.assertEqual([r["税込金額"] for r in rows], [-4299])

    def test_tax_from_a_negative_total(self):
        self.assertEqual(inclusive_tax_amount(-1100, 10), -100)

    def test_the_model_is_asked_about_refunds(self):
        self.assertIn("レジマイナス", receipt_prompt())
        self.assertIn("is_refund", receipt_schema()["required"])

    def test_refunds_are_saved_to_the_cloud(self):
        pro = (Path(__file__).resolve().parents[1] / "kakutei_pro.py").read_text(encoding="utf-8")
        for name in ('record.get("税込金額")) == 0', 'new_tx["amount"]) == 0', 'tx.get("amount")) == 0'):
            self.assertIn(name, pro)


if __name__ == "__main__":
    unittest.main()
