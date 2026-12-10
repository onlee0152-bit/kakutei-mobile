"""勘定科目の自動分類の品質改善（2026-12-10）の単体テスト。

1) プロンプトに判定基準が入ること
2) 取引先の学習ヒントが既存履歴から導出できること（DB スキーマ変更なし）
3) 確信度のパースと「要確認」フラグ（low / リスト外フォールバック）

Gemini は呼ばない。client_factory を差し替えてプロンプトの受け渡しだけ見る。
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_receipt import (  # noqa: E402
    analyze_receipt_bytes,
    analyze_receipts_parallel,
    build_store_category_hints,
    normalize_receipt,
    normalize_store_name,
    receipt_prompt,
    receipt_schema,
    receipt_to_record,
)

BASE = {
    "date": "2026-12-01",
    "store": "セブンイレブン",
    "category": "消耗品費",
    "amount": 1200,
    "tax_rate": 10,
    "tax_amount": 109,
    "invoice_no": "",
    "payment_method": "現金",
    "summary": "文房具",
}


class _PromptCaptureClient:
    """analyze の引数（プロンプト）を記録するだけのフェイク。"""

    def __init__(self, payload):
        self.payload = payload
        self.prompts = []

    def analyze(self, data, mime_type, model, prompt, schema):
        self.prompts.append(prompt)
        return self.payload


class PromptGuidelinesTest(unittest.TestCase):
    def test_prompt_includes_category_guidelines(self):
        prompt = receipt_prompt()
        # 混同しやすい境界が文章で固定されていること
        self.assertIn("判定基準", prompt)
        self.assertIn("会議費", prompt)
        self.assertIn("接待交際費", prompt)
        self.assertIn("旅費交通費", prompt)
        self.assertIn("車両費", prompt)
        self.assertIn("租税公課", prompt)
        self.assertIn("品目", prompt)

    def test_prompt_asks_for_confidence(self):
        prompt = receipt_prompt()
        self.assertIn("category_confidence", prompt)
        self.assertIn("low", prompt)

    def test_prompt_without_hints_has_no_history_section(self):
        self.assertNotIn("過去の分類", receipt_prompt())
        self.assertNotIn("過去の分類", receipt_prompt({}))

    def test_prompt_with_hints_lists_store_categories(self):
        prompt = receipt_prompt({"セブンイレブン": "消耗品費", "JR東日本": "旅費交通費"})
        self.assertIn("過去の分類", prompt)
        self.assertIn("セブンイレブン: 消耗品費", prompt)
        self.assertIn("JR東日本: 旅費交通費", prompt)

    def test_prompt_ignores_invalid_hint_categories(self):
        prompt = receipt_prompt({"謎の店": "存在しない科目"})
        self.assertNotIn("謎の店", prompt)


class SchemaConfidenceTest(unittest.TestCase):
    def test_schema_has_optional_confidence(self):
        schema = receipt_schema()
        self.assertIn("category_confidence", schema["properties"])
        # 任意項目: required には入れない（無い応答でも壊れない）
        self.assertNotIn("category_confidence", schema["required"])
        self.assertIn("category", schema["required"])


class NormalizeConfidenceTest(unittest.TestCase):
    def test_missing_confidence_defaults_to_high(self):
        item = normalize_receipt(BASE)
        self.assertEqual(item["category_confidence"], "high")
        self.assertFalse(item["needs_review"])

    def test_low_confidence_flags_review(self):
        item = normalize_receipt({**BASE, "category_confidence": "low"})
        self.assertEqual(item["category_confidence"], "low")
        self.assertTrue(item["needs_review"])

    def test_confidence_is_case_insensitive(self):
        item = normalize_receipt({**BASE, "category_confidence": "LOW"})
        self.assertEqual(item["category_confidence"], "low")
        self.assertTrue(item["needs_review"])

    def test_unknown_confidence_value_defaults_to_high(self):
        item = normalize_receipt({**BASE, "category_confidence": "medium"})
        self.assertEqual(item["category_confidence"], "high")
        self.assertFalse(item["needs_review"])

    def test_empty_category_falls_back_to_zappi_and_flags(self):
        item = normalize_receipt({**BASE, "category": ""})
        self.assertEqual(item["category"], "雑費")
        self.assertTrue(item["needs_review"])

    def test_missing_category_flags_review(self):
        item = normalize_receipt({})
        self.assertEqual(item["category"], "雑費")
        self.assertTrue(item["needs_review"])

    def test_unknown_category_is_kept_but_flagged(self):
        # 従来どおり未知の科目名は保持するが、黙って確定せず要確認にする
        item = normalize_receipt({**BASE, "category": "特別な科目"})
        self.assertEqual(item["category"], "特別な科目")
        self.assertTrue(item["needs_review"])

    def test_record_carries_review_flag(self):
        flagged = receipt_to_record({**BASE, "category_confidence": "low"})
        self.assertTrue(flagged["要確認"])
        clean = receipt_to_record(BASE)
        self.assertFalse(clean["要確認"])


class StoreNameNormalizeTest(unittest.TestCase):
    def test_fullwidth_and_spaces_are_unified(self):
        self.assertEqual(
            normalize_store_name("セブン イレブン"), normalize_store_name("セブンイレブン")
        )
        self.assertEqual(normalize_store_name("ＡＢＣ商店"), normalize_store_name("abc商店"))
        self.assertEqual(normalize_store_name("  JR 東日本 "), normalize_store_name("JR東日本"))


class BuildStoreHintsTest(unittest.TestCase):
    def test_consistent_store_becomes_hint(self):
        rows = [
            {"取引先・店名": "セブンイレブン", "勘定科目": "消耗品費", "日付": "2026-11-01"},
            {"取引先・店名": "セブンイレブン", "勘定科目": "消耗品費", "日付": "2026-11-15"},
            {"取引先・店名": "セブンイレブン", "勘定科目": "会議費", "日付": "2026-11-20"},
        ]
        hints = build_store_category_hints(rows)
        self.assertEqual(hints.get("セブンイレブン"), "消耗品費")

    def test_single_record_store_becomes_hint(self):
        rows = [{"partner": "JR東日本", "category": "旅費交通費", "tx_date": "2026-11-01"}]
        hints = build_store_category_hints(rows)
        self.assertEqual(hints.get("JR東日本"), "旅費交通費")

    def test_split_history_gives_no_hint(self):
        # 1 件ずつ割れている（一貫しない）履歴は学習しない
        rows = [
            {"取引先・店名": "カフェ", "勘定科目": "会議費", "日付": "2026-11-01"},
            {"取引先・店名": "カフェ", "勘定科目": "接待交際費", "日付": "2026-11-02"},
        ]
        self.assertEqual(build_store_category_hints(rows), {})

    def test_tie_is_broken_by_most_recent(self):
        rows = [
            {"取引先・店名": "カフェ", "勘定科目": "会議費", "日付": "2026-11-01"},
            {"取引先・店名": "カフェ", "勘定科目": "会議費", "日付": "2026-11-03"},
            {"取引先・店名": "カフェ", "勘定科目": "接待交際費", "日付": "2026-11-05"},
            {"取引先・店名": "カフェ", "勘定科目": "接待交際費", "日付": "2026-11-07"},
        ]
        hints = build_store_category_hints(rows)
        self.assertEqual(hints.get("カフェ"), "接待交際費")

    def test_db_shape_rows_are_accepted(self):
        rows = [
            {"partner": "Amazon", "category": "消耗品費", "tx_date": "2026-11-01"},
            {"partner": "Amazon", "category": "消耗品費", "tx_date": "2026-11-02"},
        ]
        self.assertEqual(build_store_category_hints(rows).get("Amazon"), "消耗品費")

    def test_un_shape_rows_with_flow_column(self):
        # UN の df_all 形（取引先・内容 / 区分）。入金行は学習対象外。
        rows = [
            {"取引先・内容": "取引先A", "勘定科目": "消耗品費", "区分": "出金", "日付": "2026-11-01"},
            {"取引先・内容": "取引先A", "勘定科目": "消耗品費", "区分": "出金", "日付": "2026-11-02"},
            {"取引先・内容": "売上先B", "勘定科目": "消耗品費", "区分": "入金", "日付": "2026-11-03"},
        ]
        hints = build_store_category_hints(rows)
        self.assertEqual(hints.get("取引先A"), "消耗品費")
        self.assertNotIn("売上先B", hints)

    def test_store_name_variants_are_merged(self):
        rows = [
            {"取引先・店名": "セブン イレブン", "勘定科目": "消耗品費", "日付": "2026-11-01"},
            {"取引先・店名": "セブンイレブン", "勘定科目": "消耗品費", "日付": "2026-11-02"},
        ]
        hints = build_store_category_hints(rows)
        self.assertEqual(len(hints), 1)
        self.assertEqual(list(hints.values()), ["消耗品費"])

    def test_unknown_categories_and_empty_rows_are_skipped(self):
        rows = [
            {"取引先・店名": "", "勘定科目": "消耗品費"},
            {"取引先・店名": "店X", "勘定科目": "存在しない科目"},
            {"取引先・店名": "店Y", "勘定科目": ""},
            "not-a-dict",
            None,
        ]
        self.assertEqual(build_store_category_hints(rows), {})

    def test_max_hints_caps_output(self):
        rows = []
        for i in range(40):
            rows.append(
                {"取引先・店名": f"店{i}", "勘定科目": "消耗品費", "日付": "2026-11-01"}
            )
        self.assertEqual(len(build_store_category_hints(rows, max_hints=5)), 5)


class AnalyzePassesHintsTest(unittest.TestCase):
    def test_analyze_receipt_bytes_passes_hints_to_prompt(self):
        client = _PromptCaptureClient(json.dumps(BASE))
        result = analyze_receipt_bytes(
            "dummy-key",
            b"img",
            client_factory=lambda key: client,
            store_hints={"セブンイレブン": "消耗品費"},
            sleep_fn=lambda s: None,
        )
        self.assertEqual(result["category"], "消耗品費")
        self.assertEqual(len(client.prompts), 1)
        self.assertIn("セブンイレブン: 消耗品費", client.prompts[0])
        self.assertIn("判定基準", client.prompts[0])

    def test_analyze_receipt_bytes_without_hints(self):
        client = _PromptCaptureClient(json.dumps(BASE))
        analyze_receipt_bytes(
            "dummy-key",
            b"img",
            client_factory=lambda key: client,
            sleep_fn=lambda s: None,
        )
        self.assertNotIn("過去の分類", client.prompts[0])

    def test_parallel_passes_hints_to_every_item(self):
        client = _PromptCaptureClient(json.dumps(BASE))
        results = analyze_receipts_parallel(
            "dummy-key",
            [
                {"data_bytes": b"a", "mime_type": "image/jpeg"},
                {"data_bytes": b"b", "mime_type": "image/jpeg"},
            ],
            client_factory=lambda key: client,
            store_hints={"JR東日本": "旅費交通費"},
            sleep_fn=lambda s: None,
        )
        self.assertTrue(all(r["ok"] for r in results))
        self.assertEqual(len(client.prompts), 2)
        for prompt in client.prompts:
            self.assertIn("JR東日本: 旅費交通費", prompt)


class PerPersonDiningRuleTest(unittest.TestCase):
    """飲食の1人あたり1万円ルール（2026-12-10追加、2024年改正）。

    人数が読めれば税込合計÷人数で 会議費/接待交際費 を振り分け、
    読めなければ人数を推測せず、合計1万円超の飲食は要確認にする。
    """

    def test_prompt_asks_for_party_count(self):
        prompt = receipt_prompt()
        self.assertIn("party_count", prompt)
        self.assertIn("1人あたり", prompt)
        self.assertIn("10,000円", prompt)

    def test_schema_has_optional_party_count(self):
        schema = receipt_schema()
        self.assertIn("party_count", schema["properties"])
        self.assertNotIn("party_count", schema["required"])

    def _dining(self, amount, party_count, category="会議費"):
        return normalize_receipt(
            {
                **BASE,
                "store": "レストラン",
                "category": category,
                "amount": amount,
                "party_count": party_count,
            }
        )

    def test_per_person_within_limit_is_meeting(self):
        item = self._dining(18000, 2)
        self.assertEqual(item["category"], "会議費")
        self.assertEqual(item["party_count"], 2)

    def test_per_person_exactly_limit_is_meeting(self):
        item = self._dining(30000, 3)
        self.assertEqual(item["category"], "会議費")

    def test_per_person_over_limit_is_entertainment(self):
        item = self._dining(24000, 2)
        self.assertEqual(item["category"], "接待交際費")

    def test_model_entertainment_can_move_to_meeting(self):
        item = self._dining(9000, 1, category="接待交際費")
        self.assertEqual(item["category"], "会議費")

    def test_unknown_party_count_over_limit_flags_review(self):
        item = self._dining(30000, 0)
        self.assertEqual(item["category"], "会議費")
        self.assertEqual(item["category_confidence"], "low")
        self.assertTrue(item["needs_review"])

    def test_unknown_party_count_within_limit_is_not_flagged(self):
        # 合計1万円以下なら人数にかかわらず1人あたりも1万円以下
        item = self._dining(8000, 0)
        self.assertFalse(item["needs_review"])

    def test_non_dining_category_is_untouched(self):
        item = normalize_receipt({**BASE, "amount": 30000, "party_count": 2})
        self.assertEqual(item["category"], "消耗品費")
        self.assertFalse(item["needs_review"])

    def test_invalid_party_count_is_unknown(self):
        item = self._dining(30000, "3名")
        self.assertEqual(item["party_count"], 0)
        self.assertTrue(item["needs_review"])

    def test_per_person_just_over_limit_is_entertainment(self):
        # 1人あたり 10,001 円（境界のすぐ上）は接待交際費
        item = self._dining(20002, 2)
        self.assertEqual(item["category"], "接待交際費")

    def test_rule_clears_review_when_party_count_known(self):
        # 人数が読めればルールで科目が確定するため、モデルが low を返して
        # いても要確認にしない
        item = normalize_receipt(
            {
                **BASE,
                "store": "レストラン",
                "category": "接待交際費",
                "category_confidence": "low",
                "amount": 18000,
                "party_count": 2,
            }
        )
        self.assertEqual(item["category"], "会議費")
        self.assertFalse(item["needs_review"])

    def test_rule_clears_review_when_party_count_known_over_limit(self):
        item = normalize_receipt(
            {
                **BASE,
                "store": "レストラン",
                "category": "会議費",
                "category_confidence": "low",
                "amount": 24000,
                "party_count": 2,
            }
        )
        self.assertEqual(item["category"], "接待交際費")
        self.assertFalse(item["needs_review"])

    def test_unknown_party_total_exactly_limit_is_meeting(self):
        # 合計ちょうど10,000円なら人数にかかわらず1人あたりも10,000円以下。
        # モデルが接待交際費を選んでいても会議費に確定し直し、要確認にしない
        item = self._dining(10000, 0, category="接待交際費")
        self.assertEqual(item["category"], "会議費")
        self.assertFalse(item["needs_review"])

    def test_unknown_party_total_just_over_limit_flags_review(self):
        # 合計 10,001 円は人数次第で結論が変わるため、モデルの選択を
        # 残したうえで要確認にする
        item = self._dining(10001, 0, category="接待交際費")
        self.assertEqual(item["category"], "接待交際費")
        self.assertTrue(item["needs_review"])

    def test_unknown_party_within_limit_clears_low(self):
        # 合計1万円以下はルールで会議費が確定するため、モデル low でも
        # 要確認にしない
        item = normalize_receipt(
            {
                **BASE,
                "store": "カフェ",
                "category": "接待交際費",
                "category_confidence": "low",
                "amount": 8000,
                "party_count": 0,
            }
        )
        self.assertEqual(item["category"], "会議費")
        self.assertFalse(item["needs_review"])

    def test_negative_party_count_is_unknown(self):
        item = self._dining(30000, -2)
        self.assertEqual(item["party_count"], 0)
        self.assertTrue(item["needs_review"])

    def test_missing_party_count_is_unknown(self):
        item = self._dining(30000, None)
        self.assertEqual(item["party_count"], 0)
        self.assertTrue(item["needs_review"])

    def test_rule_does_not_clear_review_for_non_dining(self):
        # 飲食以外の科目にはルールは介入しない（low のまま要確認を維持）
        item = normalize_receipt(
            {**BASE, "category_confidence": "low", "amount": 30000, "party_count": 2}
        )
        self.assertEqual(item["category"], "消耗品費")
        self.assertTrue(item["needs_review"])


if __name__ == "__main__":
    unittest.main()
