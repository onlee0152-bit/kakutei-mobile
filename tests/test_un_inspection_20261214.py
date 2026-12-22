"""UN検収（2026-12-14）修正の回帰テスト。

最優先: 今日使っていいお金は月予算基準（残高基準にしない）、
安心の余白はデータ不足表示＋24ヶ月以上上限。
"""
import unittest
from datetime import date
from pathlib import Path

from un_common import (
    auth_error_hint,
    calculate_dual_runway,
    legal_markdown,
    monthly_budget_allowance,
    personal_category_label,
    runway_data_sufficient,
    runway_months_label,
)

ROOT = Path(__file__).resolve().parent.parent
UN = (ROOT / "un_cashflow.py").read_text(encoding="utf-8")
PRO = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")
LEGAL_HTML = (ROOT / "docs" / "legal.html").read_text(encoding="utf-8")
SHELL = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")


class MonthlyBudgetAllowanceTest(unittest.TestCase):
    def test_budget_formula_and_daily(self):
        # 収入30万 − 固定費12万 − 貯蓄目標3万 − 税金取り置き1万 = 月予算14万
        # 今月支出2万を引いた残り12万を残り日数で割る（12/14 → 18日）
        info = monthly_budget_allowance(
            income=300_000,
            fixed_expense=120_000,
            savings_goal=30_000,
            tax_reserve_monthly=10_000,
            spent_this_month=20_000,
            today=date(2026, 12, 14),
        )
        self.assertTrue(info["ready"])
        self.assertEqual(info["budget"], 140_000)
        self.assertEqual(info["remaining"], 120_000)
        self.assertEqual(info["days_left"], 18)
        self.assertEqual(info["daily"], 120_000 // 18)

    def test_not_ready_without_income_or_fixed(self):
        self.assertFalse(
            monthly_budget_allowance(income=0, fixed_expense=100_000)["ready"]
        )
        self.assertFalse(
            monthly_budget_allowance(income=300_000, fixed_expense=0)["ready"]
        )

    def test_overspent_month_is_zero_not_balance_based(self):
        info = monthly_budget_allowance(
            income=200_000,
            fixed_expense=150_000,
            spent_this_month=80_000,
            today=date(2026, 12, 14),
        )
        self.assertEqual(info["remaining"], 0)
        self.assertEqual(info["daily"], 0)

    def test_ui_uses_budget_not_balance(self):
        self.assertIn("monthly_budget_allowance(", UN)
        self.assertIn("収入と固定費を設定すると表示されます", UN)
        self.assertNotIn("daily_allowance(spendable)", UN)
        self.assertNotIn("spendable = max(0, current_cash", UN)


class RunwayDisplayTest(unittest.TestCase):
    def test_cap_24_months(self):
        self.assertEqual(runway_months_label(219.8), "24ヶ月以上")
        self.assertEqual(runway_months_label(24.0, prefix="あと "), "あと 24ヶ月以上")
        self.assertEqual(runway_months_label(2.4), "2.4 ヶ月")
        self.assertEqual(runway_months_label(None), "—")

    def test_data_sufficiency(self):
        # レシート2枚・1ヶ月分・固定費なし → 不足
        self.assertFalse(runway_data_sufficient(months_count=1, fixed_monthly_expense=0))
        self.assertFalse(runway_data_sufficient(months_count=0, fixed_monthly_expense=0))
        self.assertTrue(runway_data_sufficient(months_count=1, fixed_monthly_expense=80_000))
        self.assertTrue(runway_data_sufficient(months_count=2, fixed_monthly_expense=0))

    def test_dual_runway_labels_capped(self):
        result = calculate_dual_runway(
            current_cash=497_735, avg_monthly_out=2_265
        )
        self.assertEqual(result["quit_label"], "あと 24ヶ月以上")

    def test_ui_shows_data_insufficient(self):
        self.assertIn('"データ不足"', UN)
        self.assertIn("runway_data_sufficient(", UN)


class WordingAndLabelsTest(unittest.TestCase):
    def test_login_hint_points_to_shared_account(self):
        hint = auth_error_hint("Invalid login credentials")
        self.assertIn("レシー撮ると同じアカウントです", hint)
        self.assertNotIn("UN（金持ちのキャッシュフロー）と同じ", hint)

    def test_personal_category_labels(self):
        self.assertEqual(personal_category_label("会議費"), "食費・交際")
        self.assertEqual(personal_category_label("消耗品費"), "日用品")
        self.assertEqual(personal_category_label("旅費交通費"), "交通費")
        self.assertEqual(personal_category_label("地代家賃"), "住まい")
        self.assertEqual(personal_category_label("売上・入金"), "収入")
        self.assertEqual(personal_category_label("未知の科目"), "未知の科目")

    def test_english_kickers_gone(self):
        for label in (
            "TODAY / DAILY",
            "TAX RESERVE",
            "02 / RUNWAY",
            "KEEP GOING",
            "IF YOU QUIT",
            "MONTHLY FLOW",
            "WHERE IT GOES",
            "THREE VESSELS",
        ):
            self.assertNotIn(label, UN)

    def test_plain_terms(self):
        self.assertIn("安心の余白（何ヶ月暮らせるか）", UN)
        self.assertIn("税金の取り置き", UN)
        self.assertIn("安心の余白（何ヶ月暮らせるか）", SHELL)

    def test_net_cf_sign(self):
        self.assertIn("累計の収支", UN)
        self.assertNotIn("累計のプラス（純CF）", UN)

    def test_disclaimer_in_terms_and_ui(self):
        self.assertIn("投資助言・金融商品の勧誘を行うものではありません", legal_markdown())
        self.assertIn("投資助言・金融商品の勧誘を行うものではありません", LEGAL_HTML)
        self.assertIn("投資助言ではありません", UN)


class UiFixesTest(unittest.TestCase):
    def test_guest_card_fixed_height_and_numbering(self):
        # 2026-12-18：4枚の説明カードは新しい体験画面（components/un_trial）に
        # 置き換えた。手取り月給は体験画面の「給料日」で入れる。
        self.assertIn('component(key="un_trial", default=None)', UN)
        trial = (Path(__file__).resolve().parents[1] / "components" / "un_trial" / "index.html").read_text(encoding="utf-8")
        self.assertIn("手取り月給", trial)
        self.assertNotIn("height: 232px", UN)

    def test_scroll_top_on_nav(self):
        self.assertIn("_request_scroll_top()", UN)
        self.assertIn("win.scrollTo(0, 0)", UN)

    def test_upgrade_gate_compact_until_opened(self):
        self.assertIn("有料プランの最終確認を見る", UN)
        self.assertIn("_gate_open_key", UN)

    def test_chart_dark_transparent_yen_labels(self):
        self.assertIn('background="transparent"', UN)
        self.assertIn("金額ラベル", UN)
        self.assertIn("mark_text(", UN)

    def test_detail_amount_and_personal_column(self):
        self.assertIn('format="¥%,d"', UN)
        self.assertIn('"生活分類"', UN)
        self.assertIn("personal_category_label", UN)

    def test_deletion_sync_both_apps(self):
        # レシー撮る側の行削除 → クラウド DELETE（UNにも反映）
        self.assertIn('"DELETE"', PRO)
        self.assertIn("行削除もクラウドへ同期する", PRO)
        # UN明細側の削除もクラウド DELETE
        self.assertIn('"DELETE"', UN)

    def test_already_applied_items_present(self):
        # 同意・特商法・OGP・パスワード8文字は反映済み（確認のみ）
        self.assertIn("TERMS_CONSENT_LABEL", UN)
        self.assertIn("代表者：李粲淑", legal_markdown())
        self.assertIn("info@onleeone.com", legal_markdown())
        self.assertIn('property="og:title"', SHELL)
        self.assertIn('name="twitter:card"', SHELL)
        self.assertIn("パスワード（8文字以上）", UN)


if __name__ == "__main__":
    unittest.main()
