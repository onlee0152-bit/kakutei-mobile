"""消費税率 1%（2027-04-01〜の飲食料品）と「要確認」の扱い。

分からない税率を 10% に置き換えないことを、保存・表示・書き出しの共通部品で確かめる。
"""
import csv
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_common import (  # noqa: E402
    TAX_RATE_LABELS,
    TAX_RATE_UNKNOWN,
    build_detail_csv,
    coerce_tax_rate,
    tax_rate_label,
    transaction_patch_payload,
)
from un_receipt import (  # noqa: E402
    JOURNAL_CSV_FORMATS,
    JournalTaxRateError,
    build_journal_csv,
    journal_block_reason,
    receipt_to_transaction,
)


def _record(rate):
    return {"日付": "2027-04-02", "取引先・店名": "店", "勘定科目": "雑費",
            "税込金額": 1010, "税率(%)": rate}


class CoerceTest(unittest.TestCase):
    def test_known_rates_and_labels_round_trip(self):
        for rate in (10, 8, 1, 0, TAX_RATE_UNKNOWN):
            self.assertEqual(coerce_tax_rate(rate), rate)
            self.assertEqual(coerce_tax_rate(tax_rate_label(rate)), rate)
        self.assertEqual(
            TAX_RATE_LABELS,
            ("10%", "8%（軽減）", "1%（軽減）", "0%（対象外）", "要確認"),
        )
        self.assertEqual(coerce_tax_rate(8.0), 8)
        self.assertEqual(coerce_tax_rate("対象外"), 0)

    def test_unreadable_values_are_unknown(self):
        for raw in (None, "", float("nan"), "5%", 1.5, "about 10", False):
            self.assertEqual(coerce_tax_rate(raw), TAX_RATE_UNKNOWN, raw)


class StorageTest(unittest.TestCase):
    def test_un_save_keeps_the_rate(self):
        for rate in (8, 1, 0):
            row = receipt_to_transaction({"tax_rate": rate, "amount": 1000}, "a@b.jp")
            self.assertEqual(row["tax_rate"], rate)
        row = receipt_to_transaction({"amount": 1000}, "a@b.jp")
        self.assertEqual(row["tax_rate"], TAX_RATE_UNKNOWN)

    def test_patch_sees_change_between_unknown_and_zero(self):
        base = {"tx_date": "2027-04-02", "partner": "店", "amount": 100}
        payload = transaction_patch_payload(
            {**base, "tax_rate": TAX_RATE_UNKNOWN}, {**base, "tax_rate": 0}
        )
        self.assertEqual(payload["tax_rate"], 0)


class ExportTest(unittest.TestCase):
    def test_detail_csv_shows_needs_confirmation(self):
        data = build_detail_csv([_record(TAX_RATE_UNKNOWN), _record(1)])
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        col = rows[0].index("税率(%)")
        self.assertEqual([rows[1][col], rows[2][col]], ["要確認", "1"])

    def test_journal_csv_is_not_made_for_unknown_rate(self):
        for rate in (TAX_RATE_UNKNOWN, ""):
            records = [_record(10), _record(rate)]
            for key in JOURNAL_CSV_FORMATS:
                self.assertIn("1件", journal_block_reason(records, key))
                with self.assertRaises(JournalTaxRateError):
                    build_journal_csv(records, key)

    def test_one_percent_goes_out_only_to_freee(self):
        records = [_record(10), _record(1)]
        data = build_journal_csv(records, "freee").decode("cp932")
        rows = list(csv.reader(io.StringIO(data)))
        self.assertEqual([rows[1][16], rows[2][16]], ["課対仕入10%", "課対仕入1%（軽）"])
        for key in ("mf", "yayoi"):
            with self.assertRaises(JournalTaxRateError):
                build_journal_csv(records, key)

    def test_one_percent_before_april_2027_is_not_exported(self):
        early = {**_record(1), "日付": "2027-03-31"}
        self.assertIn("期間", journal_block_reason([early], "freee"))
        with self.assertRaises(JournalTaxRateError):
            build_journal_csv([early], "freee")

    def test_journal_csv_still_works_for_past_rates(self):
        records = [_record(10), _record(8), _record(0)]
        self.assertEqual(journal_block_reason(records), "")
        for key in JOURNAL_CSV_FORMATS:
            self.assertTrue(build_journal_csv(records, key))


if __name__ == "__main__":
    unittest.main()
