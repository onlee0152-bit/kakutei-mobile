"""un_referral（無料枠・招待コード・アプリ別紹介特典の確定条件と上限）の純粋ロジック。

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
    APP_RESHITORU,
    APP_UN,
    FREE_DAILY_LIMIT,
    FREE_MONTHLY_LIMIT,
    PAID_MONTHLY_LIMIT,
    REWARD_CREDIT,
    REWARD_STRIPE_TRIAL,
    REWARD_TRIAL,
    apply_stripe_reward,
    bump_monthly_usage,
    bump_usage,
    card_body,
    card_title,
    claim,
    confirm_ready,
    credit_amount_yen,
    customer_outstanding_credit_yen,
    decide_reward_mode,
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
    parse_confirm,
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
    """Pro の無料お試しは「月（日本時間）30件」まで（2026-12-17 に 150件から変更）。月が変われば 0 に戻る。"""

    def test_limit_is_30_and_daily_stays_10_for_un(self):
        self.assertEqual(FREE_MONTHLY_LIMIT, 30)
        self.assertEqual(PAID_MONTHLY_LIMIT, 1000)
        # UN 側の日割りは据え置き（同じモジュールを共有するため壊さない）
        self.assertEqual(FREE_DAILY_LIMIT, 10)

    def test_remaining_counts_down_and_stops_at_zero(self):
        self.assertEqual(monthly_remaining(0), 30)
        self.assertEqual(monthly_remaining(20), 10)
        self.assertEqual(monthly_remaining(29), 1)
        self.assertEqual(monthly_remaining(30), 0)
        self.assertEqual(monthly_remaining(450), 0)
        self.assertEqual(monthly_remaining("bad"), 30)
        self.assertFalse(is_monthly_limit_reached(29))
        self.assertTrue(is_monthly_limit_reached(30))
        self.assertTrue(is_monthly_limit_reached(31))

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
        self.assertEqual(monthly_status_text(20), "FREE 今月の使用 20/30 件（残り 10 件）")
        self.assertEqual(
            monthly_status_text(0, suffix=" ・ UN自動同期中"),
            "FREE 今月の使用 0/30 件（残り 30 件） ・ UN自動同期中",
        )
        self.assertEqual(monthly_free_badge_text(), "FREE ・ 月30件まで")
        self.assertIn("月30件", monthly_limit_reached_text())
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

        targets = share_targets(link, APP_RESHITORU)
        self.assertIn("line.me", targets["line"])
        self.assertIn("twitter.com/intent/tweet", targets["x"])
        self.assertTrue(targets["mail"].startswith("mailto:?"))
        self.assertIn("K7QM2345", share_text(link, APP_RESHITORU))
        self.assertIn("レシー撮る", share_text(link, APP_RESHITORU))
        self.assertEqual(
            share_text(link, APP_RESHITORU),
            "レシー撮るは、レシートを撮るだけで明細になるアプリです。"
            f"月{FREE_MONTHLY_LIMIT}件まで無料で使えます。"
            "このリンクから会員登録して最初のレシートを読み込むと、"
            f"お互いに有料プランのStandardが1ヶ月無料になる特典もあります。 {link}",
        )
        # メール本文の空白が「+」にならない
        self.assertNotIn("+", targets["mail"].split("body=", 1)[1])
        self.assertNotIn("撮るだけ確定申告", share_text(link, APP_RESHITORU))
        # UN の共有文は UN の条件（支払い登録で無料期間延長）
        self.assertIn("無料期間が1ヶ月延びます", share_text(link, APP_UN))
        self.assertNotIn("Standard", share_text(link, APP_UN))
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
        self.assertIn("まだ特典は始まっていません", trial_summary(None, 0, NOW))
        self.assertIn("お支払い方法を登録", trial_summary(None, 0, NOW, app=APP_UN))
        self.assertIn(
            "最初のレシートを登録",
            trial_summary(None, 0, NOW, app=APP_RESHITORU),
        )
        self.assertIn(
            "Standard無料期間中",
            trial_summary(end, 1, NOW, app=APP_RESHITORU),
        )
        self.assertIn(
            "最初のレシート登録で",
            trial_summary(None, 0, NOW, app=APP_RESHITORU, claim_status="pending"),
        )
        self.assertIn(
            "お支払い方法の登録で",
            trial_summary(None, 0, NOW, app=APP_UN, claim_status="pending"),
        )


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
        self.assertIn("特典期間中", membership_portal_note(MEMBERSHIP_TRIAL))


class ConfirmConditionTest(unittest.TestCase):
    """確定条件はアプリ別（レシー撮る: 最初のレシート登録 / UN: 支払い登録）。"""

    def test_reshitoru_confirms_on_first_receipt(self):
        self.assertFalse(confirm_ready(APP_RESHITORU, receipt_count=0))
        self.assertTrue(confirm_ready(APP_RESHITORU, receipt_count=1))
        self.assertTrue(confirm_ready(APP_RESHITORU, receipt_count=300))
        # 支払い登録だけでは確定しない（無料登録＋最初の1件が条件）
        self.assertFalse(
            confirm_ready(APP_RESHITORU, receipt_count=0, billing_status="active")
        )

    def test_un_confirms_on_payment_registration(self):
        for status in ("trialing", "active", "past_due"):
            self.assertTrue(confirm_ready(APP_UN, billing_status=status))
        for status in ("", "incomplete", "canceled", "unpaid"):
            self.assertFalse(confirm_ready(APP_UN, billing_status=status))
        # レシート登録だけでは確定しない
        self.assertFalse(confirm_ready(APP_UN, receipt_count=10))


class RewardModeTest(unittest.TestCase):
    """特典の渡し方: 無料期間延長 / Stripe trial_end 延長 / 残高クレジット。"""

    def test_un_trialing_extends_stripe_trial(self):
        self.assertEqual(decide_reward_mode(APP_UN, "trialing"), REWARD_STRIPE_TRIAL)

    def test_paying_users_get_credit(self):
        # すでに課金中の人は無料期間を延ばしても意味がないため次回請求から差し引く
        self.assertEqual(decide_reward_mode(APP_UN, "active"), REWARD_CREDIT)
        self.assertEqual(decide_reward_mode(APP_RESHITORU, "active"), REWARD_CREDIT)
        self.assertEqual(decide_reward_mode(APP_RESHITORU, "past_due"), REWARD_CREDIT)

    def test_free_users_get_trial_period(self):
        self.assertEqual(decide_reward_mode(APP_RESHITORU, ""), REWARD_TRIAL)
        self.assertEqual(decide_reward_mode(APP_UN, ""), REWARD_TRIAL)
        self.assertEqual(decide_reward_mode(APP_UN, "canceled"), REWARD_TRIAL)

    def test_credit_is_capped_at_three_months_outstanding(self):
        # レシー撮る Standard 月550円・UN 月880円。未使用クレジットは最大3ヶ月分
        self.assertEqual(credit_amount_yen(APP_RESHITORU, 0), 550)
        self.assertEqual(credit_amount_yen(APP_RESHITORU, 1000), 550)
        self.assertEqual(credit_amount_yen(APP_RESHITORU, 1300), 350)
        self.assertEqual(credit_amount_yen(APP_RESHITORU, 1650), 0)
        self.assertEqual(credit_amount_yen(APP_RESHITORU, 9999), 0)
        self.assertEqual(credit_amount_yen(APP_UN, 0), 880)
        self.assertEqual(credit_amount_yen(APP_UN, 2640), 0)

    def test_card_bodies_are_per_app(self):
        self.assertIn("Standard（月1,000件まで）", card_body(APP_RESHITORU))
        self.assertTrue(
            card_body(APP_RESHITORU).startswith(
                f"レシー撮るは月{FREE_MONTHLY_LIMIT}件まで無料で使えます。"
            )
        )
        self.assertEqual(card_title(APP_RESHITORU), "無料アプリを友達に紹介")
        self.assertEqual(card_title(APP_UN), "友達紹介で 互いに1ヶ月無料")
        self.assertIn("最初のレシートを登録", card_body(APP_RESHITORU))
        self.assertNotIn("UN を1ヶ月", card_body(APP_RESHITORU))
        self.assertIn("お支払い方法の登録", card_body(APP_UN))
        self.assertIn("1ヶ月→2ヶ月", card_body(APP_UN))


class _FakeStripe:
    """Stripe の代役。呼び出しを記録するだけ（実 API には接続しない）。"""

    api_key = ""

    def __init__(self, balance=0):
        self.balance = balance
        self.modified = []
        self.credits = []
        outer = self

        class Subscription:
            @staticmethod
            def modify(subscription_id, **params):
                outer.modified.append((subscription_id, params))

        class Customer:
            @staticmethod
            def retrieve(customer_id):
                return {"id": customer_id, "balance": outer.balance}

            @staticmethod
            def create_balance_transaction(customer_id, **params):
                outer.credits.append((customer_id, params))

        self.Subscription = Subscription
        self.Customer = Customer


class _Snapshot:
    def __init__(self, subscription_id="sub_1", customer_id="cus_1", trial_end=None):
        self.subscription_id = subscription_id
        self.customer_id = customer_id
        self.trial_end = trial_end


class ApplyStripeRewardTest(unittest.TestCase):
    def test_stripe_trial_extends_to_absolute_end_once(self):
        stripe = _FakeStripe()
        target = NOW + timedelta(days=90)
        reward = {
            "kind": REWARD_STRIPE_TRIAL,
            "ends_at": target.isoformat(),
            "side": "invitee",
            "invitee_email": "b@example.com",
            "app": APP_UN,
        }
        snapshot = _Snapshot(trial_end=NOW + timedelta(days=60))
        self.assertTrue(apply_stripe_reward(stripe, "sk_test", reward, snapshot))
        self.assertEqual(len(stripe.modified), 1)
        self.assertEqual(stripe.modified[0][1]["trial_end"], int(target.timestamp()))
        # すでに延びていれば二重に延ばさない
        snapshot2 = _Snapshot(trial_end=target)
        self.assertTrue(apply_stripe_reward(stripe, "sk_test", reward, snapshot2))
        self.assertEqual(len(stripe.modified), 1)

    def test_credit_uses_idempotency_key(self):
        stripe = _FakeStripe()
        reward = {
            "kind": REWARD_CREDIT,
            "amount_jpy": 550,
            "side": "inviter",
            "invitee_email": "b@example.com",
            "app": APP_RESHITORU,
        }
        self.assertTrue(apply_stripe_reward(stripe, "sk_test", reward, _Snapshot()))
        customer_id, params = stripe.credits[0]
        self.assertEqual(customer_id, "cus_1")
        self.assertEqual(params["amount"], -550)
        self.assertEqual(params["currency"], "jpy")
        self.assertTrue(params["idempotency_key"].startswith("referral-reshitoru-inviter-"))

    def test_trial_reward_needs_no_stripe(self):
        self.assertTrue(
            apply_stripe_reward(None, "", {"kind": REWARD_TRIAL}, None)
        )

    def test_outstanding_credit_reads_negative_balance(self):
        stripe = _FakeStripe(balance=-1000)
        self.assertEqual(
            customer_outstanding_credit_yen(stripe, "sk_test", "cus_1"), 1000
        )
        stripe.balance = 300
        self.assertEqual(
            customer_outstanding_credit_yen(stripe, "sk_test", "cus_1"), 0
        )


class ParseConfirmTest(unittest.TestCase):
    def test_parse_confirm_and_status_pending_rewards(self):
        end = (NOW + timedelta(days=90)).isoformat()
        result = parse_confirm(
            {
                "ok": True,
                "reason": "confirmed",
                "inviter_email": "a@example.com",
                "trial_ends_at": end,
                "invite_count": 1,
                "pending_rewards": [
                    {
                        "side": "invitee",
                        "kind": "stripe_trial",
                        "amount_jpy": 0,
                        "ends_at": end,
                        "invitee_email": "b@example.com",
                        "inviter_email": "a@example.com",
                    }
                ],
            },
            APP_UN,
        )
        self.assertTrue(result["ok"])
        self.assertIn("無料期間が1ヶ月延びました", result["message"])
        self.assertEqual(len(result["pending_rewards"]), 1)
        self.assertEqual(result["pending_rewards"][0]["kind"], "stripe_trial")

        status = parse_status(
            {
                "code": "K7QM2345",
                "trial_ends_at": end,
                "invite_count": 2,
                "invited_by": "a@example.com",
                "claim_status": "pending",
                "pending_rewards": [],
            },
            APP_RESHITORU,
        )
        self.assertEqual(status["app"], APP_RESHITORU)
        self.assertEqual(status["claim_status"], "pending")
        self.assertEqual(status["invite_count"], 2)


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
        # 受付（pending）では特典はまだ付かない。確定条件の案内を出す
        pending = parse_claim(
            {"ok": True, "reason": "pending", "inviter_email": "A@Example.com"},
            APP_RESHITORU,
        )
        self.assertTrue(pending["ok"])
        self.assertIn("最初のレシートを登録", pending["message"])
        self.assertEqual(pending["inviter_email"], "a@example.com")
        pending_un = parse_claim({"ok": True, "reason": "pending"}, APP_UN)
        self.assertIn("お支払い方法の登録", pending_un["message"])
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
