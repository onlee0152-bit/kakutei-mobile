"""A段階（バグ・信頼）修正の単体テスト。

- C5: format_jst_datetime が UTC の created_at を日本時間で表示する
- C6: find_similar_transactions が「日付・区分・金額が同じで取引先が違う」行だけを拾う
"""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from un_common import find_similar_transactions, format_jst_datetime


class FormatJstDatetimeTest(unittest.TestCase):
    def test_utc_iso_is_converted_to_jst(self):
        # Supabase の timestamptz（UTC）をそのまま出すと 06:07 になるケース
        self.assertEqual(format_jst_datetime("2026-12-01T06:07:00+00:00"), "2026-12-01 15:07")

    def test_z_suffix(self):
        self.assertEqual(format_jst_datetime("2026-12-01T06:07:00Z"), "2026-12-01 15:07")

    def test_date_boundary_rolls_over(self):
        self.assertEqual(format_jst_datetime("2026-12-01T16:30:00+00:00"), "2026-12-02 01:30")

    def test_empty_and_unparseable(self):
        self.assertEqual(format_jst_datetime(""), "")
        self.assertEqual(format_jst_datetime(None), "")
        self.assertEqual(format_jst_datetime("not-a-date"), "not-a-date")


class FindSimilarTransactionsTest(unittest.TestCase):
    ROWS = [
        {"tx_date": "2026-12-01", "flow_type": "出金", "partner": "その他", "amount": 170},
        {"tx_date": "2026-12-01", "flow_type": "出金", "partner": "コンビニ", "amount": 500},
        {"tx_date": "2026-11-30", "flow_type": "出金", "partner": "その他", "amount": 170},
        {"tx_date": "2026-12-01", "flow_type": "入金", "partner": "その他", "amount": 170},
    ]

    def test_finds_same_date_flow_amount_different_partner(self):
        found = find_similar_transactions(self.ROWS, "2026-12-01", "出金", 170, "雑費その他")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["partner"], "その他")

    def test_exact_partner_is_excluded(self):
        # 取引先まで同じものは row_hash の完全重複チェック側で処理する
        found = find_similar_transactions(self.ROWS, "2026-12-01", "出金", 170, "その他")
        self.assertEqual(found, [])

    def test_no_match(self):
        self.assertEqual(find_similar_transactions(self.ROWS, "2026-12-02", "出金", 170, "x"), [])
        self.assertEqual(find_similar_transactions([], "2026-12-01", "出金", 170, "x"), [])


if __name__ == "__main__":
    unittest.main()
