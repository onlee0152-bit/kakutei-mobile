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
    FIXED_FLOW_EXPENSE,
    FIXED_FLOW_INCOME,
    LEGACY_FIXED_INCOME_ID,
    EMAIL_CONFIRMATION_SENT_MESSAGE,
    EMAIL_NOT_CONFIRMED_MESSAGE,
    MONITOR_PORTAL_NOTE,
    auth_error_hint,
    auth_response_user,
    calculate_dual_runway,
    calculate_un_score,
    classify_cf_attribute,
    classify_membership,
    clean_text,
    dedupe_row_hashes,
    email_confirmation_state,
    friendly_ocr_error,
    is_already_registered_error,
    is_email_not_confirmed_error,
    is_missing,
    is_rate_limit_error,
    lookup_membership,
    make_row_hash,
    mask_ref,
    membership_portal_note,
    normalize_date,
    normalize_essential_items,
    normalize_fixed_items,
    normalize_flow_type,
    parse_id_list,
    parse_yen,
    records_signature,
    choose_membership,
    safe_email_html,
    should_show_stripe_portal,
    summarize_essential_items,
    summarize_fixed_items,
    supabase_project_ref,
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


class MembershipKindTest(unittest.TestCase):
    def test_stripe_member_wins_over_monitor_list(self):
        # モニター枠でも実際に Stripe で契約していれば、解約導線を消さない
        self.assertEqual(
            classify_membership("a@example.com", ["a@example.com"], stripe_member=True),
            "stripe",
        )

    def test_monitor_without_stripe_subscription(self):
        self.assertEqual(
            classify_membership("a@example.com", ["a@example.com"]), "monitor"
        )

    def test_free(self):
        self.assertEqual(classify_membership("a@example.com", ["b@example.com"]), "free")
        self.assertEqual(classify_membership("", []), "free")

    def test_email_matching_is_case_and_space_insensitive(self):
        self.assertEqual(
            classify_membership(" A@Example.com ", ["a@example.com"]), "monitor"
        )

    def test_portal_only_for_stripe(self):
        self.assertTrue(should_show_stripe_portal("stripe"))
        self.assertFalse(should_show_stripe_portal("monitor"))
        self.assertFalse(should_show_stripe_portal("passcode"))
        self.assertFalse(should_show_stripe_portal("free"))
        self.assertFalse(should_show_stripe_portal(""))
        self.assertFalse(should_show_stripe_portal(None))

    def test_monitor_note(self):
        self.assertEqual(membership_portal_note("monitor"), MONITOR_PORTAL_NOTE)
        self.assertIn("モニター特別枠としてご利用中です（Stripe決済不要）", MONITOR_PORTAL_NOTE)
        self.assertIn("自動で有料プランへ移行", MONITOR_PORTAL_NOTE)
        self.assertIn("期限は設定されておらず", MONITOR_PORTAL_NOTE)
        self.assertEqual(membership_portal_note("stripe"), "")
        self.assertEqual(membership_portal_note("free"), "")


class CalculateUnScoreTest(unittest.TestCase):
    def test_strong_surplus_without_waste(self):
        result = calculate_un_score(income=1_300_000, expense=150_000)
        self.assertEqual(result["score"], 60)
        self.assertEqual(result["stage"], "Stage 3：循環（好機待機）")
        self.assertTrue(result["feedback"])

    def test_invest_ratio_adds_points(self):
        base = calculate_un_score(income=1_000_000, expense=500_000)
        invested = calculate_un_score(income=1_000_000, expense=500_000, invest=75_000)
        self.assertGreater(invested["score"], base["score"])
        self.assertEqual(invested["invest_ratio"], 15.0)

    def test_watch_ratio_deducts_points(self):
        clean = calculate_un_score(income=1_000_000, expense=500_000, invest=75_000)
        wasted = calculate_un_score(
            income=1_000_000, expense=500_000, invest=75_000, watch=100_000
        )
        self.assertLess(wasted["score"], clean["score"])
        self.assertEqual(wasted["watch_ratio"], 20.0)

    def test_negative_surplus_never_goes_below_zero(self):
        result = calculate_un_score(
            income=400_000, expense=600_000, invest=0, watch=300_000
        )
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["stage"], "Stage 1：整頓のはじまり")
        self.assertLess(result["surplus"], 0)

    def test_missing_data_gives_zero_with_guidance(self):
        empty = calculate_un_score()
        self.assertEqual(empty["score"], 0)
        self.assertIn("記録", empty["feedback"])
        no_income = calculate_un_score(income=0, expense=100_000)
        self.assertIn("固定収入", no_income["feedback"])
        no_expense = calculate_un_score(income=300_000, expense=0)
        self.assertIn("支出", no_expense["feedback"])

    def test_stage_follows_score(self):
        best = calculate_un_score(income=1_000_000, expense=100_000, invest=100_000)
        self.assertLessEqual(best["score"], 100)
        self.assertEqual(best["stage"], "Stage 4：資産が働く")
        for income, expense in ((300_000, 300_000), (1_000_000, 600_000), (1_000_000, 300_000)):
            self.assertIn("Stage", calculate_un_score(income=income, expense=expense)["stage"])

    def test_yen_strings_are_parsed(self):
        result = calculate_un_score(income="¥1,000,000", expense="500,000")
        self.assertEqual(result["surplus"], 500_000)


class CalculateDualRunwayTest(unittest.TestCase):
    def test_surplus_shows_monthly_plus(self):
        result = calculate_dual_runway(
            current_cash=1_000_000,
            tax_reserve=200_000,
            avg_monthly_out=300_000,
            monthly_fixed_income=350_000,
            avg_variable_income=20_000,
        )
        self.assertEqual(result["monthly_surplus"], 70_000)
        self.assertEqual(result["now_label"], "黒字ペース（毎月 +¥70,000）")
        self.assertIsNone(result["now_months"])
        self.assertEqual(result["quit_label"], "あと 2.7 ヶ月")
        self.assertEqual(result["net_cash"], 800_000)

    def test_deficit_counts_down_both_scenarios(self):
        result = calculate_dual_runway(
            current_cash=900_000,
            tax_reserve=100_000,
            avg_monthly_out=250_000,
            monthly_fixed_income=0,
            avg_variable_income=100_000,
        )
        self.assertEqual(result["monthly_surplus"], -150_000)
        self.assertEqual(result["now_label"], "あと 5.3 ヶ月")
        self.assertEqual(result["quit_label"], "あと 3.2 ヶ月")

    def test_quitting_uses_cash_after_tax_reserve(self):
        result = calculate_dual_runway(
            current_cash=600_000, tax_reserve=600_000, avg_monthly_out=100_000
        )
        self.assertEqual(result["net_cash"], 0)
        self.assertEqual(result["quit_label"], "あと 0.0 ヶ月")

    def test_break_even(self):
        result = calculate_dual_runway(
            current_cash=500_000,
            avg_monthly_out=300_000,
            monthly_fixed_income=300_000,
        )
        self.assertEqual(result["monthly_surplus"], 0)
        self.assertEqual(result["now_label"], "収支均衡（余白キープ）")

    def test_no_expense_history_is_dash(self):
        result = calculate_dual_runway(
            current_cash=500_000, avg_monthly_out=0, monthly_fixed_income=200_000
        )
        self.assertEqual(result["now_label"], "—")
        self.assertEqual(result["quit_label"], "—")

    def test_negative_values_are_clamped(self):
        result = calculate_dual_runway(
            current_cash=-100_000,
            tax_reserve=-50_000,
            avg_monthly_out=-300_000,
            monthly_fixed_income=-200_000,
        )
        self.assertEqual(result["net_cash"], 0)
        self.assertEqual(result["monthly_fixed_income"], 0)
        self.assertEqual(result["now_label"], "—")

    def test_fixed_expense_adds_to_monthly_out(self):
        result = calculate_dual_runway(
            current_cash=1_000_000,
            tax_reserve=100_000,
            avg_monthly_out=200_000,
            fixed_monthly_expense=100_000,
            monthly_fixed_income=250_000,
            avg_variable_income=50_000,
        )
        self.assertEqual(result["monthly_out"], 300_000)
        self.assertEqual(result["avg_variable_out"], 200_000)
        self.assertEqual(result["fixed_monthly_expense"], 100_000)
        self.assertEqual(result["monthly_surplus"], 0)
        self.assertEqual(result["now_label"], "収支均衡（余白キープ）")
        self.assertEqual(result["quit_label"], "あと 3.0 ヶ月")

    def test_fixed_expense_alone_drives_both_runways(self):
        result = calculate_dual_runway(
            current_cash=600_000, avg_monthly_out=0, fixed_monthly_expense=200_000
        )
        self.assertEqual(result["monthly_out"], 200_000)
        self.assertEqual(result["now_label"], "あと 3.0 ヶ月")
        self.assertEqual(result["quit_label"], "あと 3.0 ヶ月")

    def test_negative_fixed_expense_is_clamped(self):
        result = calculate_dual_runway(
            current_cash=500_000, avg_monthly_out=100_000, fixed_monthly_expense=-50_000
        )
        self.assertEqual(result["fixed_monthly_expense"], 0)
        self.assertEqual(result["monthly_out"], 100_000)


class NormalizeFixedItemsTest(unittest.TestCase):
    def test_multiple_items_are_kept(self):
        items = normalize_fixed_items(
            [
                {"id": "a1", "flow_type": "入金", "name": "給与", "amount": 250_000},
                {"id": "b2", "flow_type": "出金", "name": "家賃", "amount": "80,000"},
            ]
        )
        self.assertEqual([item["id"] for item in items], ["a1", "b2"])
        self.assertEqual(items[1]["amount"], 80_000)
        self.assertEqual(items[1]["flow_type"], FIXED_FLOW_EXPENSE)

    def test_legacy_income_is_recovered_only_when_empty(self):
        items = normalize_fixed_items(None, legacy_fixed_income=250_000)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], LEGACY_FIXED_INCOME_ID)
        self.assertEqual(items[0]["flow_type"], FIXED_FLOW_INCOME)
        self.assertEqual(items[0]["name"], "固定収入（手取り）")
        self.assertEqual(items[0]["amount"], 250_000)

    def test_existing_items_win_over_legacy_column(self):
        items = normalize_fixed_items(
            [{"flow_type": "出金", "name": "家賃", "amount": 90_000}],
            legacy_fixed_income=250_000,
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "家賃")

    def test_jsonb_string_is_parsed(self):
        items = normalize_fixed_items(
            '[{"flow_type":"入金","name":"給与","amount":300000}]'
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["amount"], 300_000)

    def test_unknown_flow_and_zero_amount(self):
        items = normalize_fixed_items(
            [
                {"flow_type": "その他", "name": "謎の項目", "amount": 1_000},
                {"flow_type": "出金", "name": "0円", "amount": 0},
                {"flow_type": "出金", "name": "", "amount": -500},
            ]
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["flow_type"], FIXED_FLOW_INCOME)
        self.assertTrue(items[0]["id"])

    def test_missing_name_gets_default_label(self):
        items = normalize_fixed_items([{"flow_type": "出金", "amount": 5_000}])
        self.assertEqual(items[0]["name"], "固定支出")

    def test_ids_are_unique_even_for_identical_items(self):
        items = normalize_fixed_items(
            [
                {"flow_type": "出金", "name": "サブスク", "amount": 1_000},
                {"flow_type": "出金", "name": "サブスク", "amount": 1_000},
            ]
        )
        self.assertEqual(len(items), 2)
        self.assertNotEqual(items[0]["id"], items[1]["id"])

    def test_non_list_input_is_empty(self):
        self.assertEqual([], normalize_fixed_items({"a": 1}))
        self.assertEqual([], normalize_fixed_items("壊れた json"))
        self.assertEqual([], normalize_fixed_items([]))


class SummarizeFixedItemsTest(unittest.TestCase):
    def test_income_and_expense_totals(self):
        items = [
            {"id": "a1", "flow_type": "入金", "name": "給与", "amount": 250_000},
            {"id": "a2", "flow_type": "入金", "name": "家賃収入", "amount": 100_000},
            {"id": "b1", "flow_type": "出金", "name": "家賃", "amount": 90_000},
            {"id": "b2", "flow_type": "出金", "name": "通信費", "amount": 15_000},
        ]
        self.assertEqual(summarize_fixed_items(items), (350_000, 105_000))

    def test_empty(self):
        self.assertEqual(summarize_fixed_items([]), (0, 0))
        self.assertEqual(summarize_fixed_items(None), (0, 0))
        self.assertEqual(summarize_fixed_items("[]"), (0, 0))

    def test_legacy_income_counts_as_income(self):
        items = normalize_fixed_items(None, legacy_fixed_income=180_000)
        self.assertEqual(summarize_fixed_items(items), (180_000, 0))


class CalculateUnScoreFixedExpenseTest(unittest.TestCase):
    def test_fixed_expense_is_included_in_expense(self):
        without_fixed = calculate_un_score(income=500_000, expense=400_000)
        with_fixed = calculate_un_score(
            income=500_000, expense=400_000, fixed_monthly_expense=100_000
        )
        self.assertEqual(with_fixed["surplus"], 0)
        self.assertEqual(with_fixed["fixed_monthly_expense"], 100_000)
        self.assertLess(with_fixed["score"], without_fixed["score"])

    def test_only_fixed_expense_still_scores(self):
        result = calculate_un_score(income=500_000, expense=0, fixed_monthly_expense=200_000)
        self.assertEqual(result["surplus"], 300_000)
        self.assertGreater(result["score"], 0)
        self.assertNotIn("支出の記録がまだありません", result["feedback"])

    def test_negative_fixed_expense_is_clamped(self):
        result = calculate_un_score(income=500_000, expense=100_000, fixed_monthly_expense=-80_000)
        self.assertEqual(result["fixed_monthly_expense"], 0)
        self.assertEqual(result["surplus"], 400_000)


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


class FlowAndCategoryTest(unittest.TestCase):
    def test_normalize_flow_type(self):
        self.assertEqual(normalize_flow_type("入金"), "入金")
        self.assertEqual(normalize_flow_type("収入"), "入金")
        self.assertEqual(normalize_flow_type("出金"), "出金")
        self.assertEqual(normalize_flow_type("経費"), "出金")
        self.assertEqual(normalize_flow_type(None), "出金")

    def test_classify_cf_attribute(self):
        self.assertEqual(classify_cf_attribute("売上", "入金"), "入金・売上")
        self.assertEqual(classify_cf_attribute("広告宣伝費", "出金"), "未来への投資")
        self.assertEqual(classify_cf_attribute("会議費", "出金"), "見直し余地")
        self.assertEqual(classify_cf_attribute("消耗品費", "出金"), "日々のベース")
        self.assertEqual(classify_cf_attribute("知らない科目", "出金"), "日々のベース")


class EssentialItemsTest(unittest.TestCase):
    def test_normalize_filters_zero_and_fills_names(self):
        items = normalize_essential_items(
            [
                {"id": "es_a", "name": "電気", "amount": "8,000"},
                {"name": "", "amount": 5000},
                {"name": "水道", "amount": 0},
                "壊れた行",
            ]
        )
        self.assertEqual([item["name"] for item in items], ["電気", "生活費"])
        self.assertEqual(items[0]["amount"], 8000)
        self.assertTrue(all(item["id"] for item in items))

    def test_json_string_input(self):
        items = normalize_essential_items('[{"name": "ガス", "amount": 4000}]')
        self.assertEqual(summarize_essential_items(items), 4000)

    def test_duplicate_ids_are_reissued(self):
        items = normalize_essential_items(
            [
                {"id": "same", "name": "電気", "amount": 1000},
                {"id": "same", "name": "ガス", "amount": 2000},
            ]
        )
        self.assertEqual(len({item["id"] for item in items}), 2)

    def test_summarize_handles_garbage(self):
        self.assertEqual(summarize_essential_items(None), 0)
        self.assertEqual(summarize_essential_items(""), 0)

    def test_score_includes_essential_cost(self):
        base = calculate_un_score(income=1_000_000, expense=300_000)
        with_essential = calculate_un_score(
            income=1_000_000, expense=300_000, essential_monthly_expense=50_000
        )
        self.assertLess(with_essential["surplus"], base["surplus"])
        self.assertEqual(with_essential["essential_monthly_expense"], 50_000)

    def test_runway_includes_essential_cost(self):
        base = calculate_dual_runway(current_cash=1_000_000, avg_monthly_out=100_000)
        with_essential = calculate_dual_runway(
            current_cash=1_000_000, avg_monthly_out=100_000, essential_monthly_expense=100_000
        )
        self.assertEqual(base["monthly_out"], 100_000)
        self.assertEqual(with_essential["monthly_out"], 200_000)
        self.assertAlmostEqual(with_essential["quit_months"], 5.0)


class AuthDiagnosticsTest(unittest.TestCase):
    def test_project_ref_from_url(self):
        self.assertEqual(
            supabase_project_ref("https://iktilckjxqqhrqpzetaa.supabase.co", ""),
            "iktilckjxqqhrqpzetaa",
        )
        self.assertEqual(supabase_project_ref("", ""), "")

    def test_project_ref_from_legacy_jwt_key(self):
        import base64
        import json as _json

        payload = base64.urlsafe_b64encode(
            _json.dumps({"ref": "abcdefghijklmnopqrst"}).encode()
        ).decode().rstrip("=")
        key = f"header.{payload}.signature"
        self.assertEqual(supabase_project_ref("", key), "abcdefghijklmnopqrst")

    def test_mask_ref(self):
        self.assertEqual(mask_ref("iktilckjxqqhrqpzetaa"), "ikti…etaa")
        self.assertEqual(mask_ref("short"), "short")

    def test_error_hints(self):
        self.assertIn("パスワード", auth_error_hint("Invalid login credentials"))
        self.assertIn("確認メール", auth_error_hint("Email not confirmed"))
        self.assertIn("登録済み", auth_error_hint("User already registered"))
        self.assertIn("制限", auth_error_hint("email rate limit exceeded"))
        # Supabase の送信間隔制限（英語原文をそのまま出さない）
        security = (
            "For security purposes, you can only request this after 10 seconds."
        )
        self.assertTrue(is_rate_limit_error(security))
        self.assertIn("待って", auth_error_hint(security))
        self.assertNotIn("For security", auth_error_hint(security))
        # 知らない文言はそのまま返す（情報を落とさない）
        self.assertEqual(auth_error_hint("weird failure"), "weird failure")


class FriendlyOcrErrorTest(unittest.TestCase):
    """解析例外の原文（API の生応答）は画面に出さず、利用者向け文言に変える。"""

    RAW_503 = (
        "503 UNAVAILABLE. {'error': {'code': 503, 'message': "
        "'This model is currently experiencing high demand. Spikes in demand "
        "are usually temporary. Please try again later.', 'status': 'UNAVAILABLE'}}"
    )

    def test_busy_error_becomes_wait_message_without_raw_text(self):
        message = friendly_ocr_error(RuntimeError(self.RAW_503))
        self.assertIn("混み合っているため読み取れませんでした", message)
        self.assertIn("もう一度お試しください", message)
        # 原文（コードや JSON）は出さない
        self.assertNotIn("503", message)
        self.assertNotIn("UNAVAILABLE", message)
        self.assertNotIn("error", message)

    def test_rate_limit_is_also_busy(self):
        message = friendly_ocr_error(RuntimeError("429 RESOURCE_EXHAUSTED: quota"))
        self.assertIn("混み合っているため", message)
        self.assertNotIn("429", message)

    def test_other_errors_become_generic_message(self):
        message = friendly_ocr_error(ValueError("unexpected token in json"))
        self.assertIn("読み取れませんでした", message)
        self.assertIn("画像を確認して", message)
        self.assertNotIn("unexpected token", message)

    def test_empty_and_none_are_safe(self):
        self.assertIn("読み取れませんでした", friendly_ocr_error(None))
        self.assertIn("読み取れませんでした", friendly_ocr_error(""))


class FlowTypePatchTest(unittest.TestCase):
    def test_flow_type_change_is_in_payload_and_hash(self):
        old_tx = {
            "tx_date": "2026-12-01",
            "flow_type": "出金",
            "partner": "店",
            "category": "雑費",
            "cf_attribute": "見直し余地",
            "amount": 500,
            "memo": "",
        }
        new_tx = dict(old_tx, flow_type="入金", cf_attribute="入金・売上")
        payload = transaction_patch_payload(old_tx, new_tx, new_row_hash="newhash")
        self.assertEqual(payload["flow_type"], "入金")
        self.assertEqual(payload["cf_attribute"], "入金・売上")
        self.assertEqual(payload["row_hash"], "newhash")


class EmailConfirmationStateTest(unittest.TestCase):
    """メール確認前は使用権を渡さないための判定材料。"""

    def test_token_response_with_confirmed_user(self):
        response = {
            "access_token": "token",
            "user": {
                "email": "member@example.com",
                "email_confirmed_at": "2026-12-01T00:00:00Z",
            },
        }
        self.assertEqual("member@example.com", auth_response_user(response)["email"])
        self.assertIs(True, email_confirmation_state(response))

    def test_direct_user_with_null_confirmation_is_unconfirmed(self):
        self.assertIs(
            False,
            email_confirmation_state(
                {"email": "new@example.com", "email_confirmed_at": None}
            ),
        )
        self.assertIs(
            False,
            email_confirmation_state({"user": {"confirmed_at": ""}}),
        )

    def test_missing_confirmation_fields_are_unknown_not_confirmed(self):
        self.assertIsNone(email_confirmation_state({"access_token": "token"}))
        self.assertIsNone(email_confirmation_state({"user": {"email": "a@example.com"}}))
        self.assertIsNone(email_confirmation_state(None))
        self.assertEqual({}, auth_response_user(None))

    def test_auth_error_classification(self):
        self.assertTrue(is_email_not_confirmed_error("Email not confirmed"))
        self.assertTrue(is_email_not_confirmed_error(RuntimeError("email_not_confirmed")))
        self.assertFalse(is_email_not_confirmed_error("Invalid login credentials"))
        self.assertTrue(is_already_registered_error("User already registered"))
        self.assertTrue(is_already_registered_error("email_exists"))
        self.assertFalse(is_already_registered_error("Email not confirmed"))

    def test_signup_copy_explains_registered_email_gets_no_mail(self):
        self.assertIn("確認メールを送信しました", EMAIL_CONFIRMATION_SENT_MESSAGE)
        self.assertIn("既に登録済みの場合はメールは届きません", EMAIL_CONFIRMATION_SENT_MESSAGE)
        self.assertIn("ログインをお試しください", EMAIL_CONFIRMATION_SENT_MESSAGE)
        self.assertIn("メール確認が完了していません", EMAIL_NOT_CONFIRMED_MESSAGE)
