import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from billing_notices import (
    InMemoryNoticeStore,
    SmtpConfig,
    SmtpNotifier,
    fetch_member_subscriptions,
    render_notice_email,
    run_notice_job,
)
from un_billing import APP_RESHITORU, APP_UN, get_plan, notice_schedule, subscription_snapshot

UTC = timezone.utc


def ts(value):
    return int(value.timestamp())


def make_sub(
    *,
    sub_id="sub_1",
    app=APP_UN,
    interval="month",
    status="trialing",
    email="user@example.com",
    charge_at=None,
    started_at=None,
):
    charge_at = charge_at or datetime(2027, 2, 10, 12, tzinfo=UTC)
    plan = get_plan(app, interval)
    started_at = started_at or (charge_at - timedelta(days=60))
    return {
        "id": sub_id,
        "customer": "cus_1",
        "status": status,
        "start_date": ts(started_at),
        "created": ts(started_at),
        "billing_cycle_anchor": ts(started_at),
        "metadata": {"app": app, "interval": interval, "user_email": email},
        "trial_start": ts(charge_at - timedelta(days=60)) if status == "trialing" else None,
        "trial_end": ts(charge_at) if status == "trialing" else None,
        "current_period_start": ts(charge_at - timedelta(days=30)),
        "current_period_end": ts(charge_at),
        "cancel_at": None,
        "cancel_at_period_end": False,
        "items": {
            "data": [
                {
                    "current_period_start": ts(charge_at - timedelta(days=30)),
                    "current_period_end": ts(charge_at),
                    "price": {
                        "id": "price_inline",
                        "product": "prod_inline",
                        "unit_amount": plan.amount_jpy,
                        "recurring": {"interval": interval},
                    },
                }
            ]
        },
    }


class RecordingNotifier:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    def send(self, notice):
        if self.fail:
            raise RuntimeError("smtp down")
        self.sent.append(notice)


class RenderEmailTest(unittest.TestCase):
    def test_un_deadline_notice_states_charge_amount_deadline_and_cancel(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        notice = notice_schedule(subscription_snapshot(make_sub(charge_at=charge_at)))[0]
        subject, body = render_notice_email(notice)
        self.assertIn("解約期限", subject)
        self.assertIn("2027年01月26日", subject)  # D-15 (JST)
        self.assertIn("880円（税込）", body)
        self.assertIn("2027年02月10日", body)  # 課金予定日
        self.assertIn("解約期限: 2027年01月26日", body)
        self.assertIn("アカウント・設定", body)
        self.assertIn("https://un-cashflow.onrender.com", body)
        self.assertIn("初回課金", body)

    def test_un_reminder_after_deadline_warns_charge_will_occur(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        notice = notice_schedule(subscription_snapshot(make_sub(charge_at=charge_at)))[1]
        subject, body = render_notice_email(notice)
        self.assertIn("課金予定", subject)
        self.assertIn("解約期限は 2027年01月26日", body)

    def test_reshitoru_reminder_has_no_minimum_term(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        sub = make_sub(
            app=APP_RESHITORU,
            status="active",
            charge_at=charge_at,
            started_at=datetime(2026, 12, 20, 12, tzinfo=UTC),
        )
        notice = notice_schedule(subscription_snapshot(sub))[0]
        subject, body = render_notice_email(notice)
        self.assertIn("レシー撮る", subject)
        self.assertIn("550円（税込）", body)
        # 2026-12-17 ONLEE 決定：月額の最低3か月をなくした
        self.assertNotIn("最低3か月", body)
        self.assertIn("支払い済み期間の末日に効力", body)
        self.assertIn("https://reshitoru.onrender.com/", body)
        self.assertNotIn("解約期限:", body)


class RunNoticeJobTest(unittest.TestCase):
    def test_sends_due_once_and_skips_duplicate_on_rerun(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        now = charge_at - timedelta(days=14)  # D-15 を過ぎ、D-7 はまだ
        store = InMemoryNoticeStore()
        notifier = RecordingNotifier()
        summary = run_notice_job([make_sub(charge_at=charge_at)], notifier, store, now=now)
        self.assertEqual(summary["sent"], 1)
        self.assertEqual(notifier.sent[0].kind, "cancellation_deadline")

        again = run_notice_job([make_sub(charge_at=charge_at)], notifier, store, now=now)
        self.assertEqual(again["sent"], 0)
        self.assertEqual(again["skipped_duplicate"], 1)
        self.assertEqual(len(notifier.sent), 1)

    def test_failed_send_is_retried_next_run(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        now = charge_at - timedelta(days=6)  # D-15 と D-7 の両方が due
        store = InMemoryNoticeStore()
        failing = RecordingNotifier(fail=True)
        summary = run_notice_job([make_sub(charge_at=charge_at)], failing, store, now=now)
        self.assertEqual(summary["failed"], 2)

        ok = RecordingNotifier()
        retry = run_notice_job([make_sub(charge_at=charge_at)], ok, store, now=now)
        self.assertEqual(retry["sent"], 2)

    def test_dry_run_sends_and_claims_nothing(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        store = InMemoryNoticeStore()
        notifier = RecordingNotifier()
        summary = run_notice_job(
            [make_sub(charge_at=charge_at)],
            notifier,
            store,
            now=charge_at - timedelta(days=6),
            dry_run=True,
        )
        self.assertEqual(summary["targets"], 2)
        self.assertEqual(summary["sent"], 0)
        self.assertEqual(notifier.sent, [])
        self.assertEqual(store.rows, {})

    def test_nothing_due_before_d15(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        summary = run_notice_job(
            [make_sub(charge_at=charge_at)],
            RecordingNotifier(),
            InMemoryNoticeStore(),
            now=charge_at - timedelta(days=16),
        )
        self.assertEqual(summary["targets"], 0)


class FetchSubscriptionsTest(unittest.TestCase):
    def test_paginates_each_member_status(self):
        pages = {
            ("trialing", None): {"data": [{"id": "sub_a"}], "has_more": True},
            ("trialing", "sub_a"): {"data": [{"id": "sub_b"}], "has_more": False},
            ("active", None): {"data": [{"id": "sub_c"}], "has_more": False},
            ("past_due", None): {"data": [], "has_more": False},
        }

        class FakeSubscription:
            @staticmethod
            def list(**kwargs):
                return pages[(kwargs["status"], kwargs.get("starting_after"))]

        class FakeStripe:
            Subscription = FakeSubscription
            api_key = None

        subs = fetch_member_subscriptions(FakeStripe, "sk_test_fake")
        self.assertEqual([s["id"] for s in subs], ["sub_a", "sub_b", "sub_c"])
        self.assertEqual(FakeStripe.api_key, "sk_test_fake")


class SmtpNotifierTest(unittest.TestCase):
    def test_send_uses_smtp_login_and_message(self):
        calls = {}

        class FakeServer:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def login(self, user, password):
                calls["login"] = (user, password)

            def send_message(self, message):
                calls["message"] = message

        config = SmtpConfig(password="app-password")
        notifier = SmtpNotifier(config, smtp_factory=lambda host, port: FakeServer())
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        notice = notice_schedule(subscription_snapshot(make_sub(charge_at=charge_at)))[0]
        notifier.send(notice)
        self.assertEqual(calls["login"], ("support@onleeone.com", "app-password"))
        self.assertEqual(calls["message"]["To"], "user@example.com")
        self.assertIn("ONLEE アプリ運営", calls["message"]["From"])

    def test_send_without_password_raises(self):
        notifier = SmtpNotifier(SmtpConfig(password=""))
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        notice = notice_schedule(subscription_snapshot(make_sub(charge_at=charge_at)))[0]
        with self.assertRaises(RuntimeError):
            notifier.send(notice)

    def test_config_from_env_defaults(self):
        config = SmtpConfig.from_env({})
        self.assertEqual(config.host, "smtp.gmail.com")
        self.assertEqual(config.port, 465)
        self.assertEqual(config.sender, "support@onleeone.com")
        self.assertEqual(config.from_name, "ONLEE アプリ運営")


if __name__ == "__main__":
    unittest.main()
