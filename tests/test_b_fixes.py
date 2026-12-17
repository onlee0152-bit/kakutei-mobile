"""B段階（保存・認証）＋ FlowUp ギャップ 2 件の単体テスト。

- 日次 HUD: daily_allowance が spendable を月末までの残り日数で日割りする
- オンボーディング判定: needs_onboarding が「取引0・固定収支なし・未完了」のときだけ True
- C3: build_recover_endpoint が redirect_to をクォートして組み立てる
- C4: legal_markdown に 3 つの法的セクションと料金・解約条件が入っている
"""
import sys
import unittest
from datetime import date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from un_common import (
    build_recover_endpoint,
    daily_allowance,
    legal_markdown,
    needs_onboarding,
)


class DailyAllowanceTest(unittest.TestCase):
    def test_mid_month(self):
        info = daily_allowance(31000, date(2026, 12, 16))
        # 12/16〜12/31 は今日を含めて16日
        self.assertEqual(info["days_left"], 16)
        self.assertEqual(info["daily"], 31000 // 16)
        self.assertEqual(info["spendable"], 31000)
        self.assertEqual(info["month_end"], date(2026, 12, 31))

    def test_last_day_of_month(self):
        info = daily_allowance(5000, date(2026, 12, 31))
        self.assertEqual(info["days_left"], 1)
        self.assertEqual(info["daily"], 5000)

    def test_december_rolls_year(self):
        info = daily_allowance(100, date(2026, 12, 1))
        self.assertEqual(info["month_end"], date(2026, 12, 31))
        self.assertEqual(info["days_left"], 31)

    def test_february_leap_year(self):
        info = daily_allowance(2900, date(2028, 2, 1))
        self.assertEqual(info["days_left"], 29)
        self.assertEqual(info["daily"], 100)

    def test_zero_and_negative_spendable(self):
        self.assertEqual(daily_allowance(0, date(2026, 12, 1))["daily"], 0)
        self.assertEqual(daily_allowance(-1000, date(2026, 12, 1))["daily"], 0)

    def test_datetime_input(self):
        info = daily_allowance(3000, datetime(2026, 12, 30, 23, 59))
        self.assertEqual(info["days_left"], 2)
        self.assertEqual(info["daily"], 1500)


class NeedsOnboardingTest(unittest.TestCase):
    def test_fresh_user_needs_onboarding(self):
        self.assertTrue(needs_onboarding(0, []))
        self.assertTrue(needs_onboarding(0, None))

    def test_completed_user_is_skipped(self):
        self.assertFalse(needs_onboarding(0, [], completed=True))

    def test_user_with_transactions_is_skipped(self):
        self.assertFalse(needs_onboarding(1, []))
        self.assertFalse(needs_onboarding(25, []))

    def test_user_with_fixed_income_is_skipped(self):
        items = [{"flow_type": "入金", "name": "給与", "amount": 250000}]
        self.assertFalse(needs_onboarding(0, items))

    def test_user_with_fixed_expense_is_skipped(self):
        items = [{"flow_type": "出金", "name": "家賃", "amount": 60000}]
        self.assertFalse(needs_onboarding(0, items))


class RecoverEndpointTest(unittest.TestCase):
    def test_endpoint_quotes_redirect(self):
        ep = build_recover_endpoint("https://un-cashflow.streamlit.app/")
        self.assertTrue(ep.startswith("recover?redirect_to="))
        self.assertIn("https%3A%2F%2Fun-cashflow.streamlit.app%2F", ep)

    def test_empty_redirect(self):
        self.assertEqual(build_recover_endpoint(""), "recover?redirect_to=")


class LegalMarkdownTest(unittest.TestCase):
    def test_contains_all_sections(self):
        text = legal_markdown()
        for title in ("利用規約", "プライバシーポリシー", "特定商取引法に基づく表記・解約条件"):
            self.assertIn(title, text)

    def test_prices_and_cancellation(self):
        text = legal_markdown()
        self.assertIn("月額 880円", text)
        self.assertIn("年額 8,800円", text)
        self.assertIn("解約", text)
        self.assertIn("自動で更新", text)

    def test_confirmed_terms_2026_12(self):
        # 2026-12-11 앱별 확정 조건: 레시토루 FREE 월300건 상시 +
        # Standard 월1,000건 500/5,500엔·체험 없음·즉시 과금·월액 최소 3개월 과금,
        # UN 가입 시 결제수단 등록·처음 2개월 무료·자동과금·해지는 과금일 15일 전까지,
        # 사전 알림, 주소 -401.
        # 2026-12-17 ONLEE 결정: FREE 월30건, 월액 최소 기간 없음,
        # UN 처음 1개월(30일) 무료·해지는 과금일 전날까지.
        text = legal_markdown()
        self.assertIn("FREEで月30件", text)
        self.assertNotIn("月150件", text)
        self.assertIn("Standardは月額 550円", text)
        self.assertIn("月1,000件", text)
        self.assertNotIn("最低3か月", text)
        self.assertNotIn("3か月目", text)
        self.assertNotIn("1日10件", text)
        self.assertIn("月額 550円", text)
        self.assertIn("年額 5,500円", text)
        self.assertIn("無料体験はなく", text)
        self.assertIn("初回料金が申込時に課金", text)
        self.assertIn("最初の1ヶ月間（30日間）は無料", text)
        self.assertNotIn("2ヶ月", text)
        self.assertIn("課金日の前日まで", text)
        self.assertNotIn("15日前", text)
        self.assertIn("課金日の7日前", text)
        self.assertIn("課金日の7日前および3日前", text)  # UN の D-7・D-3
        self.assertIn("東京都中央区新富1-4-5-401", text)
        self.assertIn("03-5542-0152", text)


if __name__ == "__main__":
    unittest.main()
