"""un_common.py の単体テスト（外部依存なし）。

実行: python3 -m unittest discover -s tests -v
"""
import hashlib
import os
import sys
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_common import (  # noqa: E402
    clean_text,
    dedupe_row_hashes,
    is_missing,
    lookup_membership,
    make_row_hash,
    normalize_date,
    parse_id_list,
    parse_yen,
    records_signature,
    choose_membership,
    safe_email_html,
    transaction_patch_payload,
)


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


class CleanTextTest(unittest.TestCase):
    def test_missing_becomes_empty_string(self):
        self.assertEqual(clean_text(None), "")
        self.assertEqual(clean_text(float("nan")), "")
        self.assertEqual(clean_text("  "), "")
        self.assertEqual(clean_text("  セブン  "), "セブン")
        self.assertEqual(clean_text(0), "0")


class ParseIdListTest(unittest.TestCase):
    def test_comma_and_newline(self):
        self.assertEqual(parse_id_list("price_a, price_b\nprice_c"), ["price_a", "price_b", "price_c"])
        self.assertEqual(parse_id_list("price_a,price_a"), ["price_a"])

    def test_empty(self):
        self.assertEqual(parse_id_list(""), [])
        self.assertEqual(parse_id_list(None), [])
        self.assertEqual(parse_id_list([None, "  ", "p"]), ["p"])


class RecordsSignatureTest(unittest.TestCase):
    def test_same_content_same_signature(self):
        a = [{"日付": "2026-12-01", "税込金額": 500}]
        b = [{"税込金額": 500, "日付": "2026-12-01"}]
        self.assertEqual(records_signature(a), records_signature(b))

    def test_change_detected(self):
        a = [{"日付": "2026-12-01", "税込金額": 500}]
        b = [{"日付": "2026-12-01", "税込金額": 501}]
        self.assertNotEqual(records_signature(a), records_signature(b))

    def test_internal_keys_ignored(self):
        a = [{"日付": "2026-12-01", "_row_hash": "aaa"}]
        b = [{"日付": "2026-12-01", "_row_hash": "bbb"}]
        self.assertEqual(records_signature(a), records_signature(b))

    def test_empty(self):
        self.assertEqual(records_signature([]), records_signature(None))


def _sub(status="active", price_id="price_x", product_id="prod_1", interval="month"):
    return {
        "id": "sub_1",
        "status": status,
        "items": {
            "data": [
                {
                    "price": {
                        "id": price_id,
                        "product": product_id,
                        "recurring": {"interval": interval},
                    }
                }
            ]
        },
    }


class ChooseMembershipTest(unittest.TestCase):
    def test_active_and_trialing_are_members(self):
        self.assertEqual(choose_membership([_sub("active")]), (True, "月額プラン"))
        self.assertEqual(choose_membership([_sub("trialing", interval="year")]), (True, "年額プラン"))

    def test_past_due_keeps_membership(self):
        # カード再試行中でも即ロックアウトしない
        self.assertEqual(choose_membership([_sub("past_due")]), (True, "月額プラン"))

    def test_inactive_statuses_are_not_members(self):
        for status in ("canceled", "unpaid", "incomplete", "incomplete_expired", "paused"):
            self.assertEqual(choose_membership([_sub(status)]), (False, ""), status)

    def test_without_filters_any_active_subscription_counts(self):
        # STRIPE_PRICE_IDS / STRIPE_PRODUCT_IDS 未設定＝従来互換
        self.assertTrue(choose_membership([_sub("active", price_id="price_unknown")])[0])

    def test_price_filter(self):
        sub = _sub("active", price_id="price_other")
        self.assertFalse(choose_membership([sub], price_ids=["price_x"])[0])
        self.assertTrue(choose_membership([sub], price_ids=["price_x", "price_other"])[0])

    def test_product_filter(self):
        sub = _sub("active", product_id="prod_un")
        self.assertTrue(choose_membership([sub], product_ids=["prod_un"])[0])
        self.assertFalse(choose_membership([sub], product_ids=["prod_other"])[0])

    def test_price_or_product_match(self):
        sub = _sub("active", price_id="price_un", product_id="prod_un")
        self.assertTrue(choose_membership([sub], price_ids=["price_un"], product_ids=["prod_zzz"])[0])

    def test_active_preferred_over_past_due(self):
        subs = [_sub("past_due", interval="month"), _sub("active", interval="year")]
        self.assertEqual(choose_membership(subs), (True, "年額プラン"))

    def test_legacy_plan_shape(self):
        legacy = {
            "status": "active",
            "items": {"data": [{"plan": {"id": "plan_y", "product": "prod_y", "interval": "year"}}]},
        }
        self.assertEqual(choose_membership([legacy], product_ids=["prod_y"]), (True, "年額プラン"))


class _Obj(dict):
    def __getattr__(self, item):
        try:
            return self[item]
        except KeyError:
            raise AttributeError(item)


class _FakeStripe:
    def __init__(self, customers, subs_by_customer):
        self.api_key = ""
        self.customer_calls = []
        self.Customer = type(
            "Customer",
            (),
            {"list": staticmethod(lambda email, limit=20: _Obj({"data": customers}))},
        )
        self.Subscription = type(
            "Subscription",
            (),
            {
                "list": staticmethod(
                    lambda customer, status="all", limit=20: _Obj(
                        {"data": subs_by_customer.get(customer, [])}
                    )
                )
            },
        )


class LookupMembershipTest(unittest.TestCase):
    def test_found_on_second_customer(self):
        fake = _FakeStripe(
            [_Obj({"id": "cus_1"}), _Obj({"id": "cus_2"})],
            {"cus_1": [], "cus_2": [_sub("active", interval="year")]},
        )
        self.assertEqual(lookup_membership(fake, "sk_test", "a@example.com"), (True, "年額プラン"))
        self.assertEqual(fake.api_key, "sk_test")

    def test_no_customer(self):
        fake = _FakeStripe([], {})
        self.assertEqual(lookup_membership(fake, "sk_test", "a@example.com"), (False, ""))

    def test_missing_config(self):
        fake = _FakeStripe([_Obj({"id": "cus_1"})], {"cus_1": [_sub("active")]})
        self.assertEqual(lookup_membership(None, "sk_test", "a@example.com"), (False, ""))
        self.assertEqual(lookup_membership(fake, "", "a@example.com"), (False, ""))
        self.assertEqual(lookup_membership(fake, "sk_test", ""), (False, ""))


class TransactionPatchPayloadTest(unittest.TestCase):
    def base(self, **overrides):
        tx = {
            "tx_date": "2026-12-01",
            "partner": "セブンイレブン",
            "category": "消耗品費",
            "cf_attribute": "日々のベース",
            "amount": 500,
            "memo": "",
        }
        tx.update(overrides)
        return tx

    def test_no_change(self):
        self.assertEqual(transaction_patch_payload(self.base(), self.base()), {})

    def test_normalized_equivalents_are_not_changes(self):
        old = self.base(tx_date="2026-12-01T00:00:00Z", amount="1,000")
        new = self.base(tx_date="2026-12-01", amount=1000)
        self.assertEqual(transaction_patch_payload(old, new), {})

    def test_category_change_only(self):
        payload = transaction_patch_payload(self.base(), self.base(category="旅費交通費"))
        self.assertEqual(payload, {"category": "旅費交通費"})

    def test_cf_attribute_follows_category_edit(self):
        payload = transaction_patch_payload(
            self.base(), self.base(category="広告宣伝費", cf_attribute="未来への投資")
        )
        self.assertEqual(
            payload, {"category": "広告宣伝費", "cf_attribute": "未来への投資"}
        )

    def test_amount_change_updates_identity_hash(self):
        payload = transaction_patch_payload(
            self.base(), self.base(amount=800), new_row_hash="newhash"
        )
        self.assertEqual(payload["amount"], 800)
        self.assertEqual(payload["row_hash"], "newhash")

    def test_partner_change_updates_identity_hash(self):
        payload = transaction_patch_payload(
            self.base(), self.base(partner="ローソン"), new_row_hash="newhash"
        )
        self.assertEqual(payload["partner"], "ローソン")
        self.assertEqual(payload["row_hash"], "newhash")

    def test_memo_change_does_not_touch_hash(self):
        payload = transaction_patch_payload(
            self.base(), self.base(memo="打ち合わせ"), new_row_hash="newhash"
        )
        self.assertEqual(payload, {"memo": "打ち合わせ"})

    def test_missing_new_field_is_ignored(self):
        self.assertEqual(transaction_patch_payload(self.base(), {}), {})


class SafeEmailHtmlTest(unittest.TestCase):
    def test_at_is_broken_so_mailto_does_not_form(self):
        html_text = safe_email_html("member@example.com")
        self.assertNotIn("@", html_text)
        self.assertIn("&#64;", html_text)
        self.assertIn("member", html_text)
        self.assertIn("example.com", html_text)
        self.assertNotIn("mailto", html_text)

    def test_escapes_markup(self):
        html_text = safe_email_html('<script>@example.com')
        self.assertNotIn("<script>", html_text)
        self.assertIn("&lt;script&gt;", html_text)

    def test_missing_value(self):
        self.assertEqual(safe_email_html(None), "")
        self.assertEqual(safe_email_html(""), "")


if __name__ == "__main__":
    unittest.main()
