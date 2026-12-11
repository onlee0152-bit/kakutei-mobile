"""un_referral（1日10件／月300件の無料枠・招待コード・1ヶ月体験の上限）の純粋ロジック。

画面を動かさずに確かめられる部分をまとめる。Streamlit の画面そのものは
tests/test_app_smoke.py の ProMonthlyFreeLimitTest / ProReferralTest で見ている。

実行: python3 -m unittest tests.test_un_referral -v
"""
import unittest
from datetime import datetime, timedelta, timezone

from un_common import (
    MEMBERSHIP_FREE,
    MEMBERSHIP_MONITOR,
    MEMBERSHIP_STRIPE,
    MEMBERSHIP_TRIAL,
    classify_membership,
    membership_portal_note,
)
from un_referral import (
    FREE_DAILY_LIMIT,
    FREE_MONTHLY_LIMIT,
    PAID_MONTHLY_LIMIT,
    bump_monthly_usage,
    bump_usage,
    claim,
    count_registered_this_month,
    count_registered_today,
    daily_remaining,
    daily_status_text,
    day_key,
    extend_trial_end,
    fetch_status,
    free_badge_text,
    is_daily_limit_reached,
    is_monthly_limit_reached,
    is_self_referral,
    is_valid_code,
    limit_reached_text,
    month_key,
    monthly_free_badge_text,
    monthly_limit_reached_text,
    monthly_remaining,
    monthly_status_text,
    normalize_code,
    normalize_monthly_usage,
    normalize_usage,
    parse_claim,
    parse_status,
    referral_link,
    share_targets,
    share_text,
    trial_active,
    trial_days_left,
    trial_label,
    trial_summary,
)

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=JST)


class DailyLimitTest(unittest.TestCase):
    """無料お試しは「1日（日本時間）10件」まで。日付が変われば 0 に戻る。"""

    def test_remaining_counts_down_and_stops_at_zero(self):
        self.assertEqual(FREE_DAILY_LIMIT, 10)
        self.assertEqual(daily_remaining(0), 10)
        self.assertEqual(daily_remaining(3), 7)
        self.assertEqual(daily_remaining(10), 0)
        self.assertEqual(daily_remaining(99), 0)
        self.assertFalse(is_daily_limit_reached(9))
        self.assertTrue(is_daily_limit_reached(10))

    def test_bump_resets_when_the_jst_day_changes(self):
        usage = normalize_usage(None, NOW)
        self.assertEqual(usage, {"date": "2026-12-07", "count": 0})
        for _ in range(3):
            usage = bump_usage(usage, now=NOW)
        self.assertEqual(usage["count"], 3)
        # 同じ日なら積み上がる
        self.assertEqual(normalize_usage(usage, NOW)["count"], 3)
        # 日付が変わると 0 に戻る
        tomorrow = datetime(2026, 12, 8, 0, 5, tzinfo=JST)
        self.assertEqual(normalize_usage(usage, tomorrow), {"date": "2026-12-08", "count": 0})
        self.assertEqual(bump_usage(usage, now=tomorrow)["count"], 1)

    def test_jst_boundary_is_15_utc(self):
        before = datetime(2026, 12, 7, 14, 59, tzinfo=timezone.utc)  # JST 12-07 23:59
        after = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)  # JST 12-08 00:00
        self.assertEqual(day_key(before), "2026-12-07")
        self.assertEqual(day_key(after), "2026-12-08")
        # UTC の日付は同じ 12-07 でも、JST では翌日＝枠はリセット
        usage = {"date": "2026-12-07", "count": 10}
        self.assertEqual(normalize_usage(usage, now=after)["count"], 0)

    def test_cloud_count_uses_jst_dates(self):
        rows = [
            "2026-12-07T01:00:00+00:00",  # JST 12-07 10:00 → 今日
            "2026-12-06T15:30:00+00:00",  # JST 12-07 00:30 → 今日
            "2026-12-06T14:30:00+00:00",  # JST 12-06 23:30 → 昨日
            "",
            None,
            "not-a-date",
        ]
        self.assertEqual(count_registered_today(rows, NOW), 2)

    def test_status_texts(self):
        self.assertEqual(daily_status_text(3), "無料お試し 本日残り 7/10 件")
        self.assertEqual(
            daily_status_text(0, suffix=" ・ UN自動同期中"),
            "無料お試し 本日残り 10/10 件 ・ UN自動同期中",
        )
        self.assertEqual(free_badge_text(), "無料お試し ・ 1日10件まで")
        self.assertIn("1日10件", limit_reached_text())
        self.assertIn("日本時間の0時", limit_reached_text())


class MonthlyLimitTest(unittest.TestCase):
    """Pro の無料お試しは「月（日本時間）300件」まで。月が変われば 0 に戻る。"""

    def test_limit_is_300_and_daily_stays_10_for_un(self):
        self.assertEqual(FREE_MONTHLY_LIMIT, 300)
        self.assertEqual(PAID_MONTHLY_LIMIT, 1000)
        # UN 側の日割りは据え置き（同じモジュールを共有するため壊さない）
        self.assertEqual(FREE_DAILY_LIMIT, 10)

    def test_remaining_counts_down_and_stops_at_zero(self):
        self.assertEqual(monthly_remaining(0), 300)
        self.assertEqual(monthly_remaining(120), 180)
        self.assertEqual(monthly_remaining(299), 1)
        self.assertEqual(monthly_remaining(300), 0)
        self.assertEqual(monthly_remaining(450), 0)
        self.assertEqual(monthly_remaining("bad"), 300)
        self.assertFalse(is_monthly_limit_reached(299))
        self.assertTrue(is_monthly_limit_reached(300))
        self.assertTrue(is_monthly_limit_reached(301))

    def test_bump_resets_when_the_jst_month_changes(self):
        usage = normalize_monthly_usage(None, NOW)
        self.assertEqual(usage, {"month": "2026-12", "count": 0})
        for _ in range(3):
            usage = bump_monthly_usage(usage, now=NOW)
        self.assertEqual(usage["count"], 3)
        # 同じ月なら積み上がる（日が変わっても戻らない）
        later_day = datetime(2026, 12, 31, 23, 59, tzinfo=JST)
        self.assertEqual(normalize_monthly_usage(usage, later_day)["count"], 3)
        # 月が変わると 0 に戻る
        next_month = datetime(2027, 1, 1, 0, 5, tzinfo=JST)
        self.assertEqual(
            normalize_monthly_usage(usage, next_month), {"month": "2027-01", "count": 0}
        )
        self.assertEqual(bump_monthly_usage(usage, now=next_month)["count"], 1)

    def test_month_boundary_is_jst_not_utc(self):
        before = datetime(2026, 12, 31, 14, 59, tzinfo=timezone.utc)  # JST 12-31 23:59
        after = datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc)  # JST 01-01 00:00
        self.assertEqual(month_key(before), "2026-12")
        self.assertEqual(month_key(after), "2027-01")
        # UTC では同じ 12-31 でも、JST では翌月＝枠はリセット
        usage = {"month": "2026-12", "count": 300}
        self.assertEqual(normalize_monthly_usage(usage, now=after)["count"], 0)
        self.assertEqual(normalize_monthly_usage(usage, now=before)["count"], 300)

    def test_cloud_count_uses_jst_months(self):
        rows = [
            "2026-12-01T00:00:00+00:00",  # JST 12-01 09:00 → 今月
            "2026-11-30T15:30:00+00:00",  # JST 12-01 00:30 → 今月（UTC では 11 月）
            "2026-11-30T14:30:00+00:00",  # JST 11-30 23:30 → 先月
            "2026-12-31T14:59:00+00:00",  # JST 12-31 23:59 → 今月
            "2026-12-31T15:00:00+00:00",  # JST 01-01 00:00 → 翌月
            "",
            None,
            "not-a-date",
        ]
        self.assertEqual(count_registered_this_month(rows, NOW), 3)

    def test_status_texts(self):
        self.assertEqual(monthly_status_text(120), "FREE 今月残り 180/300 件")
        self.assertEqual(
            monthly_status_text(0, suffix=" ・ UN自動同期中"),
            "FREE 今月残り 300/300 件 ・ UN自動同期中",
        )
        self.assertEqual(monthly_free_badge_text(), "FREE ・ 月300件まで")
        self.assertIn("月300件", monthly_limit_reached_text())
        self.assertIn("Standard", monthly_limit_reached_text())
        self.assertIn("毎月1日（日本時間）", monthly_limit_reached_text())
        paid_text = monthly_limit_reached_text(1000, paid=True)
        self.assertIn("Standard上限（月1,000件）", paid_text)


class ReferralCodeTest(unittest.TestCase):
    def test_normalize_and_validate(self):
        self.assertEqual(normalize_code(" ab12 -cd "), "AB12CD")
        self.assertEqual(normalize_code(["k7qm2345"]), "K7QM2345")
        self.assertTrue(is_valid_code("K7QM2345"))
        self.assertTrue(is_valid_code("k7qm2345"))
        self.assertFalse(is_valid_code(""))
        self.assertFalse(is_valid_code("AB"))  # 短すぎる
        self.assertFalse(is_valid_code("%%%%"))
        self.assertFalse(is_valid_code("A1" * 20))  # 長すぎる

    def test_link_and_share_targets(self):
        link = referral_link("https://kakutei.example.app/", "k7qm2345")
        self.assertEqual(link, "https://kakutei.example.app/?ref=K7QM2345")
        self.assertEqual(referral_link("https://kakutei.example.app", "K7QM2345"), link)
        self.assertEqual(referral_link("", "K7QM2345"), "")
        self.assertEqual(referral_link("https://kakutei.example.app", ""), "")

        targets = share_targets(link)
        self.assertIn("line.me", targets["line"])
        self.assertIn("twitter.com/intent/tweet", targets["x"])
        self.assertTrue(targets["mail"].startswith("mailto:?"))
        self.assertIn("K7QM2345", share_text(link))
        self.assertIn("レシー撮る", share_text(link))
        self.assertNotIn("撮るだけ確定申告", share_text(link))
        self.assertEqual(share_targets(""), {})

    def test_self_referral_is_detected(self):
        self.assertTrue(is_self_referral("Me@Example.com ", "me@example.com"))
        self.assertFalse(is_self_referral("a@example.com", "b@example.com"))
        self.assertFalse(is_self_referral("", ""))


class TrialGrantTest(unittest.TestCase):
    """招待1人につき30日、合計は最大90日（3ヶ月）まで。"""

    def test_first_invite_grants_one_month(self):
        self.assertEqual(extend_trial_end(None, now=NOW), NOW + timedelta(days=30))

    def test_invites_stack_up_to_three_months(self):
        first = extend_trial_end(None, now=NOW)
        second = extend_trial_end(first, now=NOW)
        third = extend_trial_end(second, now=NOW)
        fourth = extend_trial_end(third, now=NOW)
        self.assertEqual(first, NOW + timedelta(days=30))
        self.assertEqual(second, NOW + timedelta(days=60))
        self.assertEqual(third, NOW + timedelta(days=90))
        # 4人目以降は 90 日を超えない
        self.assertEqual(fourth, NOW + timedelta(days=90))

    def test_expired_trial_restarts_from_today(self):
        old = NOW - timedelta(days=100)
        self.assertEqual(extend_trial_end(old, now=NOW), NOW + timedelta(days=30))

    def test_near_the_cap_is_capped_from_today(self):
        almost = NOW + timedelta(days=85)
        self.assertEqual(extend_trial_end(almost, now=NOW), NOW + timedelta(days=90))

    def test_active_and_days_left(self):
        end = NOW + timedelta(days=30)
        self.assertTrue(trial_active(end, NOW))
        self.assertEqual(trial_days_left(end, NOW), 30)
        # 24時間未満の端数は 1 日として数える
        self.assertEqual(trial_days_left(end - timedelta(hours=1), NOW), 30)
        self.assertFalse(trial_active(NOW - timedelta(seconds=1), NOW))
        self.assertEqual(trial_days_left(NOW, NOW), 0)
        self.assertEqual(trial_label(None, NOW), "")
        self.assertIn("残り 30日", trial_label(end, NOW))
        self.assertIn("最大3ヶ月", trial_label(end, NOW))

    def test_summary_text(self):
        end = NOW + timedelta(days=12)
        self.assertIn("残り 12日", trial_summary(end, 2, NOW))
        self.assertIn("招待 2人", trial_summary(end, 2, NOW))
        self.assertIn("終了しました", trial_summary(NOW - timedelta(days=1), 2, NOW))
        self.assertIn("まだ無料体験は始まっていません", trial_summary(None, 0, NOW))


class TrialMembershipTest(unittest.TestCase):
    """体験中は Stripe 契約と同じく「会員」として扱う（優先順位は Stripe > 特別枠 > 体験）。"""

    def test_trial_counts_as_member(self):
        self.assertEqual(
            classify_membership("a@example.com", (), trial_active=True), MEMBERSHIP_TRIAL
        )
        self.assertEqual(
            classify_membership("a@example.com", (), trial_active=False), MEMBERSHIP_FREE
        )
        # 実際に Stripe で契約していれば、解約・カード変更の導線を消さない
        self.assertEqual(
            classify_membership("a@example.com", (), stripe_member=True, trial_active=True),
            MEMBERSHIP_STRIPE,
        )
        self.assertEqual(
            classify_membership("m@example.com", ["m@example.com"], trial_active=True),
            MEMBERSHIP_MONITOR,
        )
        self.assertIn("無料体験中", membership_portal_note(MEMBERSHIP_TRIAL))


class StatusPayloadTest(unittest.TestCase):
    def test_parse_status(self):
        status = parse_status(
            {
                "code": "k7qm2345",
                "trial_ends_at": "2027-01-06T03:00:00+00:00",
                "invite_count": "2",
                "invited_by": None,
            }
        )
        self.assertEqual(status["code"], "K7QM2345")
        self.assertEqual(status["invite_count"], 2)
        self.assertTrue(status["trial_ends_at"].startswith("2027-01-06"))
        self.assertEqual(parse_status("[]")["code"], "")
        self.assertEqual(parse_status([{"code": "AB12"}])["code"], "AB12")
        self.assertEqual(parse_status(None)["invite_count"], 0)

    def test_parse_claim(self):
        ok = parse_claim({"ok": True, "reason": "ok", "trial_ends_at": "", "invite_count": 1})
        self.assertTrue(ok["ok"])
        self.assertIn("受け取りました", ok["message"])
        self_referral = parse_claim({"ok": False, "reason": "self_referral"})
        self.assertFalse(self_referral["ok"])
        self.assertIn("自分の招待リンク", self_referral["message"])
        unknown = parse_claim({"ok": False, "reason": "???"})
        self.assertIn("見つかりません", unknown["message"])

    def test_invalid_code_is_rejected_without_network(self):
        result = claim("http://127.0.0.1:9", "key", "token", "??")
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "invalid_code")

    def test_fetch_status_is_none_when_rpc_is_missing(self):
        # SQL 未適用・オフラインでも画面を止めない（「準備中」に落とす）
        self.assertIsNone(fetch_status("http://127.0.0.1:9", "key", "token"))


if __name__ == "__main__":
    unittest.main()
