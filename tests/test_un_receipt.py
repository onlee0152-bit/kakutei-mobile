"""un_receipt.py（レシート解析の共通ルール）の単体テスト。

Gemini は呼ばない。client_factory を差し替えて「返答 → 画面レコード → DB行」の
変換だけを確かめる。
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_common import classify_cf_attribute, make_row_hash  # noqa: E402
from un_receipt import (  # noqa: E402
    analyze_receipt_bytes,
    build_receipt_zip,
    classify_ocr_error,
    is_pdf,
    mime_type_for,
    next_record_hash,
    normalize_receipt,
    parse_json_text,
    receipt_image_filename,
    receipt_prompt,
    receipt_to_record,
    receipt_to_transaction,
    summarize_records,
)

SAMPLE = {
    "date": "2026/12/01",
    "store": " セブンイレブン ",
    "category": "消耗品費",
    "amount": "1,200",
    "tax_rate": 10,
    "tax_amount": 109,
    "invoice_no": "T1234567890123",
    "payment_method": "クレジットカード",
    "summary": "文房具",
}


class _FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def analyze(self, data, mime_type, model, prompt, schema):
        self.calls.append((data, mime_type, model))
        return self.payload


class NormalizeReceiptTest(unittest.TestCase):
    def test_values_are_normalized(self):
        item = normalize_receipt(SAMPLE)
        self.assertEqual(item["date"], "2026-12-01")
        self.assertEqual(item["store"], "セブンイレブン")
        self.assertEqual(item["amount"], 1200)
        self.assertEqual(item["tax_rate"], 10)

    def test_missing_fields_do_not_break(self):
        item = normalize_receipt({})
        self.assertEqual(item["amount"], 0)
        self.assertEqual(item["category"], "雑費")
        self.assertEqual(item["tax_rate"], -1)
        self.assertEqual(item["invoice_no"], "")

    def test_unknown_tax_rate_is_not_replaced_with_10(self):
        for raw in (5, -1, "", None, "abc", 8.5, True):
            item = normalize_receipt({"tax_rate": raw, "amount": 1080})
            self.assertEqual(item["tax_rate"], -1, raw)
            self.assertEqual(item["tax_amount"], 0, raw)
        self.assertEqual(normalize_receipt({"tax_rate": "8"})["tax_rate"], 8)

    def test_one_percent_and_zero_are_kept(self):
        item = normalize_receipt({"tax_rate": 1, "amount": 1010})
        self.assertEqual((item["tax_rate"], item["tax_amount"]), (1, 10))
        self.assertEqual(normalize_receipt({"tax_rate": 0})["tax_rate"], 0)

    def test_prompt_offers_one_percent_and_unknown(self):
        prompt = receipt_prompt()
        self.assertIn("10 または 8 または 1 または 0", prompt)
        self.assertIn("-1", prompt)

    def test_unknown_category_is_kept(self):
        self.assertEqual(normalize_receipt({"category": "特別な科目"})["category"], "特別な科目")


class ReceiptToRecordTest(unittest.TestCase):
    def test_record_columns(self):
        record = receipt_to_record(SAMPLE, image_filename="20261201_001.jpg")
        self.assertEqual(record["日付"], "2026-12-01")
        self.assertEqual(record["取引先・店名"], "セブンイレブン")
        self.assertEqual(record["税込金額"], 1200)
        self.assertEqual(record["画像ファイル名"], "20261201_001.jpg")
        self.assertEqual(
            set(record),
            {
                "日付", "取引先・店名", "勘定科目", "税込金額", "税率(%)",
                "消費税額", "インボイス番号", "支払方法", "摘要・品目", "画像ファイル名",
                # 科目の確信度が低い行の印（科目品質改善で追加）
                "要確認",
            },
        )
        # SAMPLE は確信度の指定が無く科目も正規なので要確認ではない
        self.assertFalse(record["要確認"])


class ReceiptToTransactionTest(unittest.TestCase):
    def test_row_matches_un_transactions_shape(self):
        row = receipt_to_transaction(SAMPLE, "Member@Example.com")
        self.assertEqual(row["user_email"], "member@example.com")
        self.assertEqual(row["flow_type"], "出金")
        self.assertEqual(row["category"], "消耗品費")
        self.assertEqual(row["cf_attribute"], classify_cf_attribute("消耗品費", "出金"))
        self.assertEqual(row["source"], "kakutei_pro")
        self.assertEqual(row["amount"], 1200)
        self.assertEqual(
            row["row_hash"], make_row_hash("2026-12-01", "出金", "セブンイレブン", 1200)
        )

    def test_memo_suffix_is_appended(self):
        row = receipt_to_transaction(SAMPLE, "a@example.com", memo_suffix="12月分")
        self.assertEqual(row["memo"], "文房具 12月分")

    def test_invest_category_is_classified(self):
        row = receipt_to_transaction(
            {"date": "2026-12-01", "store": "広告社", "category": "広告宣伝費", "amount": 50000},
            "a@example.com",
        )
        self.assertEqual(row["cf_attribute"], "未来への投資")


class DuplicateReceiptTest(unittest.TestCase):
    def test_same_day_store_amount_gets_second_key(self):
        existing = [{"日付": "2026-12-01", "取引先・店名": "スタバ", "税込金額": 600}]
        first = next_record_hash([], "2026-12-01", "スタバ", 600)
        second = next_record_hash(existing, "2026-12-01", "スタバ", 600)
        self.assertEqual(first, make_row_hash("2026-12-01", "出金", "スタバ", 600))
        self.assertEqual(second, make_row_hash("2026-12-01", "出金", "スタバ", 600, seq=1))
        self.assertNotEqual(first, second)


class MimeTypeTest(unittest.TestCase):
    def test_extension_wins(self):
        self.assertEqual(mime_type_for("a.HEIC"), "image/heic")
        self.assertEqual(mime_type_for("a.pdf"), "application/pdf")
        self.assertTrue(is_pdf("scan.PDF"))
        self.assertFalse(is_pdf("photo.jpg"))

    def test_falls_back_to_declared_then_jpeg(self):
        self.assertEqual(mime_type_for("blob", "image/png"), "image/png")
        self.assertEqual(mime_type_for("blob", ""), "image/jpeg")


class AnalyzeReceiptBytesTest(unittest.TestCase):
    def test_returns_parsed_dict_and_passes_mime(self):
        client = _FakeClient(json.dumps(SAMPLE))
        result = analyze_receipt_bytes(
            "key", b"bytes", mime_type="image/jpeg", client_factory=lambda api_key: client
        )
        self.assertEqual(result["store"], " セブンイレブン ")
        self.assertEqual(client.calls[0][1], "image/jpeg")

    def test_empty_api_key_raises(self):
        with self.assertRaises(RuntimeError):
            analyze_receipt_bytes("", b"bytes")

    def test_code_fence_is_stripped(self):
        self.assertEqual(parse_json_text('```json\n{"a": 1}\n```'), {"a": 1})
        with self.assertRaises(ValueError):
            parse_json_text("[1, 2]")

    def test_error_classification(self):
        class _ApiError(Exception):
            def __init__(self, code, message):
                super().__init__(message)
                self.code = code

        self.assertEqual(
            classify_ocr_error(_ApiError(400, "API key not valid. Please pass a valid API key.")),
            "key_or_permission",
        )
        self.assertEqual(
            classify_ocr_error(_ApiError(403, "PERMISSION_DENIED")),
            "key_or_permission",
        )
        self.assertEqual(
            classify_ocr_error(_ApiError(503, "model is overloaded")),
            "quota_or_busy",
        )
        self.assertEqual(
            classify_ocr_error(TimeoutError("request timed out")), "timeout"
        )
        self.assertEqual(
            classify_ocr_error(ValueError("empty response from Gemini")), "parse"
        )

    def test_key_error_is_not_retried_and_is_logged_without_key(self):
        class _FailingClient:
            def __init__(self):
                self.calls = 0

            def analyze(self, data, mime_type, model, prompt, schema):
                self.calls += 1
                raise RuntimeError("API key not valid: secret-key-value")

        client = _FailingClient()
        with self.assertLogs("un_receipt", level="WARNING") as logs:
            with self.assertRaises(RuntimeError):
                analyze_receipt_bytes(
                    "secret-key-value",
                    b"bytes",
                    client_factory=lambda api_key: client,
                    sleep_fn=lambda seconds: None,
                )
        self.assertEqual(client.calls, 1)  # キー系エラーは再試行しない
        joined = "\n".join(logs.output)
        self.assertIn("category=key_or_permission", joined)
        self.assertNotIn("secret-key-value", joined)

    def test_busy_error_is_retried_and_logged(self):
        class _FlakyClient:
            def __init__(self):
                self.calls = 0

            def analyze(self, data, mime_type, model, prompt, schema):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("503 model is overloaded")
                return json.dumps(SAMPLE)

        client = _FlakyClient()
        with self.assertLogs("un_receipt", level="WARNING") as logs:
            result = analyze_receipt_bytes(
                "key",
                b"bytes",
                client_factory=lambda api_key: client,
                sleep_fn=lambda seconds: None,
            )
        self.assertEqual(client.calls, 2)
        self.assertEqual(result["amount"], "1,200")
        self.assertIn("category=quota_or_busy", "\n".join(logs.output))


class SummarizeTest(unittest.TestCase):
    def test_counts_and_total(self):
        result = summarize_records(
            [{"税込金額": 1200}, {"税込金額": "800"}, {"税込金額": 0}]
        )
        self.assertEqual(result, {"count": 3, "total": 2000})


class ReceiptZipTest(unittest.TestCase):
    def test_image_filename_uses_date_and_sequence(self):
        self.assertEqual("20261201_001.jpg", receipt_image_filename("2026-12-01", 1, "jpg"))
        self.assertEqual("20261201_012.pdf", receipt_image_filename("2026/12/01", 12, "PDF"))
        # 日付が読めなくても・拡張子が空でも命名は壊れない
        self.assertEqual("undated_001.jpg", receipt_image_filename("", 1, ""))

    def test_zip_contains_excel_images_and_index(self):
        import io
        import zipfile

        payload = build_receipt_zip(
            b"excel-bytes",
            "kakutei_keihi_20261204.xlsx",
            {"20261201_001.jpg": b"img-1"},
            [
                {
                    "日付": "2026-12-01",
                    "取引先・内容": "文具店",
                    "金額": 30000,
                    "画像ファイル名": "20261201_001.jpg",
                }
            ],
        )
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            self.assertEqual(
                {
                    "kakutei_keihi_20261204.xlsx",
                    "receipts/20261201_001.jpg",
                    "receipts/index.csv",
                },
                set(zf.namelist()),
            )
            self.assertEqual(b"excel-bytes", zf.read("kakutei_keihi_20261204.xlsx"))
            self.assertEqual(b"img-1", zf.read("receipts/20261201_001.jpg"))
            index = zf.read("receipts/index.csv").decode("utf-8-sig")
            self.assertIn("20261201_001.jpg", index)
            self.assertIn("文具店", index)

    def test_zip_without_excel_or_index_still_holds_images(self):
        import io
        import zipfile

        payload = build_receipt_zip(b"", "", {"a.jpg": b"x"})
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            self.assertEqual(["receipts/a.jpg"], zf.namelist())


if __name__ == "__main__":
    unittest.main()
