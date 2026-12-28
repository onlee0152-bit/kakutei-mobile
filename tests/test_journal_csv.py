"""会計ソフト向け仕訳CSV（freee / マネーフォワード / 弥生会計）の単体テスト。

画面レコード → 各ソフトの仕訳インポート形式への変換だけを確かめる
（Streamlit・Gemini は呼ばない）。形式の出典は un_receipt 側の
docstring にある公式ヘルプ・公式テンプレート。
"""
import csv
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_receipt import (  # noqa: E402
    FREEE_JOURNAL_HEADER,
    JOURNAL_CSV_FORMATS,
    MF_JOURNAL_HEADER,
    build_freee_journal_csv,
    build_journal_csv,
    build_mf_journal_csv,
    build_yayoi_journal_csv,
    counter_account_for_payment,
)

RECORD_CASH = {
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

RECORD_CARD_FOOD = {
    "日付": "2026/12/02",
    "取引先・店名": "スーパーマルエツ",
    "勘定科目": "会議費",
    "税込金額": "5,400",
    "税率(%)": 8,
    "消費税額": 400,
    "インボイス番号": "",
    "支払方法": "クレジットカード",
    "摘要・品目": "来客用弁当",
    "画像ファイル名": "",
    "要確認": False,
}

RECORD_ZERO_TRANSFER = {
    "日付": "2026-12-03",
    "取引先・店名": "法務局",
    "勘定科目": "租税公課",
    "税込金額": 2000,
    "税率(%)": 0,
    "消費税額": 0,
    "インボイス番号": "",
    "支払方法": "振込",
    "摘要・品目": "印紙",
    "画像ファイル名": "",
    "要確認": False,
}


def _rows(data: bytes) -> list[list[str]]:
    text = data.decode("cp932")
    return list(csv.reader(io.StringIO(text)))


class CounterAccountTest(unittest.TestCase):
    def test_payment_method_mapping(self):
        self.assertEqual(counter_account_for_payment("現金"), "現金")
        self.assertEqual(counter_account_for_payment("クレジットカード"), "未払金")
        self.assertEqual(counter_account_for_payment("電子マネー・QR"), "現金")
        self.assertEqual(counter_account_for_payment("振込"), "普通預金")
        self.assertEqual(counter_account_for_payment("不明"), "現金")

    def test_unknown_and_empty_fall_back_to_cash(self):
        self.assertEqual(counter_account_for_payment(""), "現金")
        self.assertEqual(counter_account_for_payment(None), "現金")
        self.assertEqual(counter_account_for_payment("何か"), "現金")


class EncodingTest(unittest.TestCase):
    def test_all_formats_are_cp932_crlf(self):
        for builder in (
            build_freee_journal_csv,
            build_mf_journal_csv,
            build_yayoi_journal_csv,
        ):
            data = builder([RECORD_CASH])
            # cp932 で往復できること（会計ソフトの想定する Shift_JIS 系）
            self.assertEqual(data.decode("cp932").encode("cp932"), data)
            self.assertIn(b"\r\n", data)


class FreeeJournalCsvTest(unittest.TestCase):
    def test_header_matches_official_template(self):
        rows = _rows(build_freee_journal_csv([]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0], ["[表題行]"] + FREEE_JOURNAL_HEADER)
        self.assertEqual(len(rows[0]), 33)
        # 公式テンプレートの先頭・末尾の項目
        self.assertEqual(FREEE_JOURNAL_HEADER[0], "日付")
        self.assertEqual(FREEE_JOURNAL_HEADER[-1], "摘要")

    def test_cash_record_row(self):
        rows = _rows(build_freee_journal_csv([RECORD_CASH]))
        self.assertEqual(len(rows), 2)
        row = rows[1]
        self.assertEqual(len(row), 33)
        self.assertEqual(row[0], "[明細行]")
        self.assertEqual(row[1], "2026/12/01")  # 日付は YYYY/MM/DD
        self.assertEqual(row[2], "1")  # 伝票番号
        self.assertEqual(row[4], "消耗品費")  # 借方勘定科目
        self.assertEqual(row[7], "セブンイレブン")  # 借方取引先
        self.assertEqual(row[15], "1200")  # 借方金額（税込）
        self.assertEqual(row[16], "課対仕入10%")  # 借方税区分
        self.assertEqual(row[17], "109")  # 借方税額
        self.assertEqual(row[18], "現金")  # 貸方勘定科目（現金払い）
        self.assertEqual(row[29], "1200")  # 貸方金額
        self.assertEqual(row[30], "対象外")  # 貸方税区分
        self.assertEqual(row[31], "0")  # 貸方税額
        # インボイス番号は摘要に残す
        self.assertIn("T1234567890123", row[32])
        self.assertIn("文房具", row[32])

    def test_card_food_record_uses_payable_and_reduced_rate(self):
        rows = _rows(build_freee_journal_csv([RECORD_CARD_FOOD]))
        row = rows[1]
        self.assertEqual(row[1], "2026/12/02")
        self.assertEqual(row[15], "5400")  # 文字列金額も数値化される
        self.assertEqual(row[16], "課対仕入8%（軽）")
        self.assertEqual(row[18], "未払金")  # クレジットカード→未払金

    def test_zero_rate_record_is_out_of_scope(self):
        rows = _rows(build_freee_journal_csv([RECORD_ZERO_TRANSFER]))
        row = rows[1]
        self.assertEqual(row[16], "対象外")
        self.assertEqual(row[18], "普通預金")  # 振込→普通預金

    def test_voucher_numbers_are_sequential(self):
        rows = _rows(
            build_freee_journal_csv(
                [RECORD_CASH, RECORD_CARD_FOOD, RECORD_ZERO_TRANSFER]
            )
        )
        self.assertEqual([r[2] for r in rows[1:]], ["1", "2", "3"])


class MfJournalCsvTest(unittest.TestCase):
    def test_header_matches_official_item_list(self):
        rows = _rows(build_mf_journal_csv([]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0], MF_JOURNAL_HEADER)
        self.assertEqual(len(rows[0]), 27)
        self.assertEqual(rows[0][0], "取引No")
        self.assertEqual(rows[0][8], "借方金額(円)")
        self.assertEqual(rows[0][-1], "最終更新者")

    def test_cash_record_row(self):
        rows = _rows(build_mf_journal_csv([RECORD_CASH]))
        self.assertEqual(len(rows), 2)
        row = rows[1]
        self.assertEqual(len(row), 27)
        self.assertEqual(row[0], "1")  # 取引No
        self.assertEqual(row[1], "2026/12/01")  # 取引日 yyyy/MM/dd
        self.assertEqual(row[2], "消耗品費")  # 借方勘定科目
        self.assertEqual(row[5], "セブンイレブン")  # 借方取引先
        self.assertEqual(row[6], "課税仕入 10%")  # 借方税区分
        self.assertEqual(row[8], "1200")  # 借方金額(円)
        self.assertEqual(row[9], "0")  # 借方税額（ガイド指示で 0）
        self.assertEqual(row[10], "現金")  # 貸方勘定科目
        self.assertEqual(row[14], "対象外")  # 貸方税区分
        self.assertEqual(row[16], "1200")  # 貸方金額(円)
        self.assertEqual(row[17], "0")  # 貸方税額
        self.assertEqual(row[18], "文房具")  # 摘要
        self.assertIn("T1234567890123", row[19])  # 仕訳メモにインボイス番号

    def test_reduced_rate_and_payable(self):
        rows = _rows(build_mf_journal_csv([RECORD_CARD_FOOD]))
        row = rows[1]
        self.assertEqual(row[6], "課税仕入 (軽)8%")
        self.assertEqual(row[10], "未払金")
        self.assertEqual(row[8], "5400")

    def test_zero_rate_uses_out_of_scope_purchase(self):
        rows = _rows(build_mf_journal_csv([RECORD_ZERO_TRANSFER]))
        self.assertEqual(rows[1][6], "対象外仕入")
        self.assertEqual(rows[1][10], "普通預金")


class YayoiJournalCsvTest(unittest.TestCase):
    def test_row_has_25_columns_and_no_header(self):
        rows = _rows(build_yayoi_journal_csv([RECORD_CASH]))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(len(row), 25)
        self.assertEqual(row[0], "2000")  # 識別フラグ（ヘッダではない）
        self.assertEqual(row[3], "2026/12/01")  # 取引日付
        self.assertEqual(row[19], "0")  # タイプ（仕訳データ）
        self.assertEqual(row[24], "no")  # 調整

    def test_cash_record_fields(self):
        row = _rows(build_yayoi_journal_csv([RECORD_CASH]))[0]
        self.assertEqual(row[4], "消耗品費")  # 借方勘定科目
        self.assertEqual(row[7], "課対仕入込10%")  # 借方税区分（税込経理）
        self.assertEqual(row[8], "1200")  # 借方金額（税込）
        self.assertEqual(row[9], "109")  # 借方税金額
        self.assertEqual(row[10], "現金")  # 貸方勘定科目
        self.assertEqual(row[13], "対象外")  # 貸方税区分
        self.assertEqual(row[14], "1200")  # 貸方金額
        self.assertEqual(row[15], "0")  # 貸方税金額
        # 摘要は「取引先＋品目」、仕訳メモにインボイス番号
        self.assertEqual(row[16], "セブンイレブン 文房具")
        self.assertIn("T1234567890123", row[21])

    def test_reduced_rate_notation(self):
        row = _rows(build_yayoi_journal_csv([RECORD_CARD_FOOD]))[0]
        self.assertEqual(row[7], "課対仕入込軽減8%")
        self.assertEqual(row[10], "未払金")
        self.assertEqual(row[8], "5400")

    def test_zero_rate_is_out_of_scope(self):
        row = _rows(build_yayoi_journal_csv([RECORD_ZERO_TRANSFER]))[0]
        self.assertEqual(row[7], "対象外")
        self.assertEqual(row[10], "普通預金")

    def test_summary_truncated_to_halfwidth_64(self):
        record = dict(RECORD_CASH)
        record["取引先・店名"] = "あ" * 40  # 全角40字 = 半角80桁分
        record["摘要・品目"] = ""
        row = _rows(build_yayoi_journal_csv([record]))[0]
        # 全角は2桁換算で 64桁 = 全角32字まで
        self.assertEqual(row[16], "あ" * 32)

    def test_empty_records_produce_empty_file(self):
        self.assertEqual(build_yayoi_journal_csv([]), b"")


class AddedCategoryAccountNameTest(unittest.TestCase):
    """2026-12-28 に足した科目は、各ソフトの標準の科目名で出す。"""

    def _debit(self, format_key, category, column):
        record = dict(RECORD_CASH, **{"勘定科目": category})
        rows = _rows(build_journal_csv([record], format_key))
        return rows[-1][column]

    def test_insurance_is_renamed_only_for_mf_and_yayoi(self):
        for key, column, expected in (
            ("freee", 4, "保険料"),
            ("mf", 2, "損害保険料"),
            ("yayoi", 4, "損害保険料"),
        ):
            self.assertEqual(expected, self._debit(key, "保険料", column))

    def test_other_added_names_are_unchanged(self):
        for category in ("仕入高", "福利厚生費", "荷造運賃"):
            for key, column in (("freee", 4), ("mf", 2), ("yayoi", 4)):
                self.assertEqual(category, self._debit(key, category, column))


class DispatchTest(unittest.TestCase):
    def test_build_journal_csv_dispatches(self):
        records = [RECORD_CASH]
        self.assertEqual(
            build_journal_csv(records, "freee"), build_freee_journal_csv(records)
        )
        self.assertEqual(
            build_journal_csv(records, "mf"), build_mf_journal_csv(records)
        )
        self.assertEqual(
            build_journal_csv(records, "yayoi"), build_yayoi_journal_csv(records)
        )

    def test_unknown_format_falls_back_to_freee(self):
        records = [RECORD_CASH]
        self.assertEqual(
            build_journal_csv(records, "unknown"),
            build_freee_journal_csv(records),
        )

    def test_formats_table_shape(self):
        self.assertEqual(set(JOURNAL_CSV_FORMATS), {"freee", "mf", "yayoi"})
        for label, suffix, builder in JOURNAL_CSV_FORMATS.values():
            self.assertTrue(label)
            self.assertTrue(suffix)
            self.assertTrue(callable(builder))


if __name__ == "__main__":
    unittest.main()
