import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_billing import (
    APP_RESHITORU,
    APP_UN,
    build_checkout_params,
    cancellation_decision,
    checkout_cancel_url,
    checkout_success_url,
    configured_price_ids,
    confirmation_lines,
    create_checkout_session,
    due_notice_targets,
    get_plan,
    lookup_billing_subscription,
    membership_status_label,
    notice_schedule,
    price_id_for_plan,
    request_cancellation,
    status_is_grace,
    status_is_member,
    subscription_snapshot,
    upcoming_notice_targets,
    yearly_discount_months,
)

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
    period_end=None,
    amount=None,
    metadata=None,
    price_id="price_inline",
    product_id="prod_inline",
    cancel_at=None,
    cancel_at_period_end=False,
    started_at=None,
):
    charge_at = charge_at or datetime(2027, 2, 10, tzinfo=UTC)
    period_end = period_end or charge_at
    plan = get_plan(app, interval) if app in (APP_UN, APP_RESHITORU) else None
    meta = {"app": app, "interval": interval, "user_email": email}
    if metadata is not None:
        meta = dict(metadata)
    started_at = started_at or (period_end - timedelta(days=30))
    return {
        "id": sub_id,
        "customer": "cus_1",
        "status": status,
        "start_date": ts(started_at),
        "created": ts(started_at),
        "billing_cycle_anchor": ts(started_at),
        "metadata": meta,
        "trial_start": ts(charge_at - timedelta(days=60)) if status == "trialing" else None,
        "trial_end": ts(charge_at) if status == "trialing" else None,
        "current_period_start": ts(period_end - timedelta(days=30)),
        "current_period_end": ts(period_end),
        "cancel_at": ts(cancel_at) if cancel_at else None,
        "cancel_at_period_end": cancel_at_period_end,
        "items": {
            "data": [
                {
                    "current_period_start": ts(period_end - timedelta(days=30)),
                    "current_period_end": ts(period_end),
                    "price": {
                        "id": price_id,
                        "product": product_id,
                        "unit_amount": amount if amount is not None else (plan.amount_jpy if plan else 880),
                        "recurring": {"interval": interval},
                    },
                }
            ]
        },
    }


class FakeList:
    def __init__(self, data):
        self.data = data


class FakeCustomer:
    calls = []
    rows = []

    @classmethod
    def list(cls, **kwargs):
        cls.calls.append(kwargs)
        return FakeList(cls.rows)


class FakeSubscription:
    calls = []
    modify_calls = []
    rows_by_customer = {}

    @classmethod
    def list(cls, **kwargs):
        cls.calls.append(kwargs)
        return FakeList(cls.rows_by_customer.get(kwargs.get("customer"), []))

    @classmethod
    def modify(cls, subscription_id, **kwargs):
        cls.modify_calls.append((subscription_id, kwargs))
        return {"id": subscription_id, **kwargs}


class FakeCheckoutSession:
    calls = []

    @classmethod
    def create(cls, **kwargs):
        cls.calls.append(kwargs)
        return {"id": "cs_test_123", "url": "https://checkout.stripe.com/test"}


class FakeStripe:
    api_key = ""
    Customer = FakeCustomer
    Subscription = FakeSubscription

    class checkout:
        Session = FakeCheckoutSession


class PlanAndCheckoutTest(unittest.TestCase):
    def setUp(self):
        FakeCustomer.calls = []
        FakeCustomer.rows = []
        FakeSubscription.calls = []
        FakeSubscription.modify_calls = []
        FakeSubscription.rows_by_customer = {}
        FakeCheckoutSession.calls = []
        FakeStripe.api_key = ""

    def test_plan_prices_are_tax_inclusive_amounts(self):
        self.assertEqual(get_plan(APP_RESHITORU, "month").amount_jpy, 550)
        self.assertEqual(get_plan(APP_RESHITORU, "year").amount_jpy, 5500)
        self.assertEqual(get_plan(APP_UN, "month").amount_jpy, 880)
        self.assertEqual(get_plan(APP_UN, "year").amount_jpy, 8800)
        # 年額の割引表示: レシー撮る5,500円は2ヶ月分、UN8,800円は2ヶ月分。
        self.assertEqual(yearly_discount_months(APP_RESHITORU), 2)
        self.assertEqual(yearly_discount_months(APP_UN), 2)

    def test_reshitoru_monthly_checkout_has_no_minimum_term(self):
        # 2026-12-17 ONLEE 決定：月額の最低3か月をなくした
        params = build_checkout_params(
            get_plan(APP_RESHITORU, "month"),
            email="user@example.com",
            app_url="https://reshitoru.example/",
        )
        self.assertEqual(
            params["metadata"]["billing_terms"], "standard_monthly_cancel_at_period_end"
        )

    def test_reshitoru_checkout_params_use_inline_price_without_trial(self):
        plan = get_plan(APP_RESHITORU, "year")
        params = build_checkout_params(
            plan,
            email=" User@Example.com ",
            app_url="https://reshitoru.example/",
        )
        self.assertEqual(params["mode"], "subscription")
        self.assertEqual(params["payment_method_collection"], "always")
        self.assertEqual(params["customer_email"], "user@example.com")
        self.assertNotIn("trial_period_days", params["subscription_data"])
        self.assertEqual(params["metadata"]["billing_terms"], "standard_yearly_cancel_at_period_end")
        self.assertEqual(params["metadata"]["app"], APP_RESHITORU)
        self.assertEqual(params["subscription_data"]["metadata"]["user_email"], "user@example.com")
        price_data = params["line_items"][0]["price_data"]
        self.assertEqual(price_data["currency"], "jpy")
        self.assertEqual(price_data["unit_amount"], 5500)
        self.assertEqual(price_data["tax_behavior"], "inclusive")
        self.assertEqual(price_data["recurring"], {"interval": "year"})
        self.assertIn("checkout=success", params["success_url"])
        self.assertIn("{CHECKOUT_SESSION_ID}", params["success_url"])
        self.assertIn("checkout=cancel", params["cancel_url"])

    def test_checkout_params_prefer_configured_price_id(self):
        plan = get_plan(APP_UN, "month")
        secrets = {"STRIPE_PRICE_UN_MONTHLY": "price_configured"}
        self.assertEqual(price_id_for_plan(plan, secrets.get), "price_configured")
        params = build_checkout_params(
            plan,
            email="user@example.com",
            app_url="https://un.example",
            price_id="price_configured",
        )
        self.assertEqual(params["line_items"], [{"price": "price_configured", "quantity": 1}])

    def test_configured_price_ids_are_app_specific(self):
        secrets = {
            "STRIPE_PRICE_UN_MONTHLY": "price_un_month",
            "STRIPE_PRICE_UN_YEARLY": "price_un_year",
            "STRIPE_PRICE_RESHITORU_MONTHLY": "price_pro_month",
        }
        self.assertEqual(
            configured_price_ids(APP_UN, secrets.get),
            ("price_un_year", "price_un_month"),
        )
        self.assertEqual(
            configured_price_ids(APP_RESHITORU, secrets.get), ("price_pro_month",)
        )

    def test_create_checkout_session_uses_fake_stripe_only(self):
        result = create_checkout_session(
            FakeStripe,
            "sk_test_fake",
            get_plan(APP_UN, "year"),
            email="user@example.com",
            app_url="https://un.example",
        )
        self.assertEqual(result.session_id, "cs_test_123")
        self.assertEqual(result.url, "https://checkout.stripe.com/test")
        self.assertEqual(FakeStripe.api_key, "sk_test_fake")
        self.assertEqual(FakeCheckoutSession.calls[0]["mode"], "subscription")

    def test_return_urls_are_app_specific(self):
        self.assertTrue(checkout_success_url("https://a.example/", APP_UN).startswith("https://a.example/?"))
        self.assertIn("billing_app=reshitoru", checkout_cancel_url("https://a.example", APP_RESHITORU))

    def test_un_checkout_params_have_30_day_trial(self):
        # 2026-12-17 ONLEE 決定：UN の無料期間を2ヶ月（60日）から1ヶ月（30日）に。
        params = build_checkout_params(
            get_plan(APP_UN, "month"),
            email="user@example.com",
            app_url="https://un.example",
        )
        self.assertEqual(params["subscription_data"]["trial_period_days"], 30)
        self.assertEqual(
            params["metadata"]["billing_terms"], "trial_30d_cancel_by_day_before"
        )

    def test_reshitoru_confirmation_lines_state_immediate_charge_and_limit(self):
        start = datetime(2026, 12, 11, tzinfo=UTC)
        text = "\n".join(confirmation_lines(get_plan(APP_RESHITORU, "month"), start_at=start))
        self.assertIn("月額 550円（税込）", text)
        self.assertIn("レシー撮る Standard 月額 550円（税込）", text)
        self.assertIn("FREEは月30件まで", text)
        self.assertIn("Standardでは月1,000件まで", text)
        # 2026-12-17 ONLEE 決定：月額の最低3か月をなくした
        self.assertNotIn("最低3か月", text)
        self.assertNotIn("3か月目", text)
        self.assertIn("解約の効力は、支払い済み期間の末日に生じます", text)
        self.assertIn("無料体験はありません", text)
        self.assertIn("初回料金 550円（税込）は、お申し込み時", text)
        self.assertIn("に課金されます", text)
        self.assertIn("解約はいつでも申請できます", text)
        self.assertIn("更新課金日の7日前", text)
        self.assertNotIn("2ヶ月", text)
        self.assertNotIn("15日前", text)

    def test_un_confirmation_lines_state_trial_auto_charge_and_deadline(self):
        start = datetime(2026, 12, 11, tzinfo=UTC)
        text = "\n".join(confirmation_lines(get_plan(APP_UN, "month"), start_at=start))
        self.assertIn("月額 880円（税込）", text)
        self.assertIn("最初の1ヶ月間（30日間）は無料", text)
        self.assertIn("自動で課金", text)
        self.assertIn("解約は課金日の前日までに申請してください", text)
        self.assertNotIn("15日前", text)
        self.assertNotIn("2ヶ月", text)
        self.assertNotIn("解約期限（課金日", text)
        self.assertIn("課金日の7日前と3日前に", text)
        # 2026-12-11 開始 → 初回課金 2027-01-10、解約期限はその前日。
        self.assertIn("初回課金日）は 2027年01月10日", text)
        self.assertIn("解約期限は 2027年01月09日", text)


class MembershipMappingTest(unittest.TestCase):
    def setUp(self):
        FakeCustomer.calls = []
        FakeCustomer.rows = []
        FakeSubscription.calls = []
        FakeSubscription.modify_calls = []
        FakeSubscription.rows_by_customer = {}

    def test_status_mapping(self):
        self.assertTrue(status_is_member("trialing"))
        self.assertTrue(status_is_member("active"))
        self.assertTrue(status_is_member("past_due"))
        self.assertTrue(status_is_grace("past_due"))
        for status in ("canceled", "incomplete", "unpaid", "paused", ""):
            self.assertFalse(status_is_member(status), status)

    def test_snapshot_and_label(self):
        snapshot = subscription_snapshot(make_sub(status="past_due"), email="user@example.com")
        self.assertTrue(snapshot.is_member)
        self.assertTrue(snapshot.is_grace)
        self.assertIn("お支払い確認中", membership_status_label(snapshot, APP_UN))
        canceled = subscription_snapshot(make_sub(status="canceled"))
        self.assertFalse(canceled.is_member)
        self.assertEqual(membership_status_label(canceled, APP_UN), "無料プラン")
        self.assertEqual(membership_status_label(None, APP_RESHITORU), "FREE")
        reshitoru = subscription_snapshot(
            make_sub(app=APP_RESHITORU, status="active")
        )
        self.assertIn("Standard有効中", membership_status_label(reshitoru, APP_RESHITORU))

    def test_lookup_by_email_filters_by_app_metadata(self):
        FakeCustomer.rows = [{"id": "cus_1"}]
        FakeSubscription.rows_by_customer = {
            "cus_1": [
                make_sub(sub_id="sub_reshitoru", app=APP_RESHITORU, interval="month"),
                make_sub(sub_id="sub_un", app=APP_UN, interval="year"),
            ]
        }
        snapshot = lookup_billing_subscription(
            FakeStripe,
            "sk_test_fake",
            app=APP_UN,
            email="user@example.com",
        )
        self.assertEqual(snapshot.subscription_id, "sub_un")
        self.assertEqual(snapshot.interval, "year")
        self.assertEqual(FakeCustomer.calls[0]["email"], "user@example.com")

    def test_lookup_prefers_saved_customer_id(self):
        FakeSubscription.rows_by_customer = {"cus_saved": [make_sub()]}
        snapshot = lookup_billing_subscription(
            FakeStripe,
            "sk_test_fake",
            app=APP_UN,
            email="user@example.com",
            customer_id="cus_saved",
        )
        self.assertEqual(snapshot.customer_id, "cus_saved")
        self.assertEqual(FakeCustomer.calls, [])

    def test_legacy_subscription_without_metadata_needs_configured_id(self):
        FakeCustomer.rows = [{"id": "cus_1"}]
        FakeSubscription.rows_by_customer = {
            "cus_1": [make_sub(metadata={}, price_id="price_legacy")]
        }
        self.assertIsNone(
            lookup_billing_subscription(
                FakeStripe, "sk_test_fake", app=APP_UN, email="user@example.com"
            )
        )
        snapshot = lookup_billing_subscription(
            FakeStripe,
            "sk_test_fake",
            app=APP_UN,
            email="user@example.com",
            price_ids=["price_legacy"],
        )
        self.assertEqual(snapshot.subscription_id, "sub_1")


class CancellationTest(unittest.TestCase):
    def setUp(self):
        FakeSubscription.modify_calls = []

    def test_deadline_boundary_cancels_before_charge(self):
        # 課金日（日本時間 2027-02-10 21:00）の前日の終わり＝2027-02-09 23:59:59 JST
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(make_sub(charge_at=charge_at))
        deadline = datetime(2027, 2, 9, 14, 59, 59, tzinfo=UTC)
        self.assertEqual(snapshot.cancellation_deadline, deadline)
        for requested in (
            charge_at - timedelta(days=29),
            charge_at - timedelta(days=14),
            deadline - timedelta(seconds=1),
            deadline,
        ):
            decision = cancellation_decision(snapshot, requested_at=requested)
            self.assertEqual(decision.action, "cancel_at_period_end")
            self.assertFalse(decision.next_charge_will_occur)
            self.assertEqual(decision.effective_at, charge_at)

    def test_after_deadline_charges_once_then_ends_next_period(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(make_sub(charge_at=charge_at, interval="month"))
        # 課金日当日（2027-02-10 00:00 JST）になった瞬間から期限後。
        decision = cancellation_decision(
            snapshot,
            requested_at=datetime(2027, 2, 9, 15, 0, 0, tzinfo=UTC),
        )
        self.assertEqual(decision.action, "cancel_at")
        self.assertTrue(decision.next_charge_will_occur)
        self.assertEqual(decision.effective_at, datetime(2027, 3, 10, 12, tzinfo=UTC))
        self.assertIn("課金が行われたうえで", decision.message())

    def test_yearly_after_deadline_ends_one_year_after_charge(self):
        charge_at = datetime(2028, 2, 29, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(
            make_sub(app=APP_UN, interval="year", status="active", period_end=charge_at)
        )
        decision = cancellation_decision(snapshot, requested_at=charge_at - timedelta(hours=1))
        self.assertEqual(decision.effective_at, datetime(2029, 2, 28, 12, tzinfo=UTC))

    def test_reshitoru_monthly_cancels_at_period_end_from_the_first_month(self):
        # 2026-12-17 ONLEE 決定：月額の最低3か月をなくした。1か月目から
        # いつ申請しても、その期間末で終わり次の課金はない。
        started_at = datetime(2026, 12, 11, 12, tzinfo=UTC)
        cases = [
            (datetime(2026, 12, 20, 12, tzinfo=UTC), datetime(2027, 1, 11, 12, tzinfo=UTC)),
            (datetime(2027, 1, 20, 12, tzinfo=UTC), datetime(2027, 2, 11, 12, tzinfo=UTC)),
            (datetime(2027, 2, 20, 12, tzinfo=UTC), datetime(2027, 3, 11, 12, tzinfo=UTC)),
            (datetime(2027, 3, 20, 12, tzinfo=UTC), datetime(2027, 4, 11, 12, tzinfo=UTC)),
        ]
        for requested_at, period_end in cases:
            snapshot = subscription_snapshot(
                make_sub(
                    app=APP_RESHITORU,
                    status="active",
                    period_end=period_end,
                    started_at=started_at,
                )
            )
            self.assertEqual(snapshot.started_at, started_at)
            self.assertIsNone(snapshot.minimum_term_end)
            self.assertIsNone(snapshot.cancellation_deadline)
            decision = cancellation_decision(snapshot, requested_at=requested_at)
            self.assertEqual(decision.action, "cancel_at_period_end")
            self.assertFalse(decision.next_charge_will_occur)
            self.assertEqual(decision.effective_at, period_end)
            self.assertNotIn("最低3か月", decision.message())

    def test_reshitoru_yearly_cancels_anytime_effective_at_period_end(self):
        charge_at = datetime(2027, 12, 11, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(
            make_sub(
                app=APP_RESHITORU,
                interval="year",
                status="active",
                period_end=charge_at,
                started_at=datetime(2026, 12, 11, 12, tzinfo=UTC),
            )
        )
        self.assertIsNone(snapshot.minimum_term_end)
        decision = cancellation_decision(
            snapshot, requested_at=datetime(2026, 12, 20, 12, tzinfo=UTC)
        )
        self.assertEqual(decision.action, "cancel_at_period_end")
        self.assertFalse(decision.next_charge_will_occur)
        self.assertEqual(decision.effective_at, charge_at)

    def test_request_cancellation_in_first_month_ends_at_period_end(self):
        started_at = datetime(2026, 12, 11, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(
            make_sub(
                app=APP_RESHITORU,
                status="active",
                period_end=datetime(2027, 1, 11, 12, tzinfo=UTC),
                started_at=started_at,
            )
        )
        request_cancellation(
            FakeStripe,
            "sk_test_fake",
            snapshot,
            requested_at=datetime(2026, 12, 20, 12, tzinfo=UTC),
        )
        _subscription_id, params = FakeSubscription.modify_calls[0]
        self.assertTrue(params["cancel_at_period_end"])
        self.assertNotIn("cancel_at", params)
        self.assertNotEqual(params["metadata"]["cancellation_next_charge"], "will_occur")

    def test_request_cancellation_records_requested_at_in_metadata(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(make_sub(charge_at=charge_at))
        requested = charge_at - timedelta(days=20)
        decision = request_cancellation(
            FakeStripe,
            "sk_test_fake",
            snapshot,
            requested_at=requested,
        )
        self.assertEqual(decision.action, "cancel_at_period_end")
        subscription_id, params = FakeSubscription.modify_calls[0]
        self.assertEqual(subscription_id, "sub_1")
        self.assertTrue(params["cancel_at_period_end"])
        self.assertEqual(
            params["metadata"]["cancellation_requested_at"], requested.isoformat()
        )
        self.assertEqual(params["metadata"]["cancellation_next_charge"], "will_not_occur")

    def test_request_cancellation_after_deadline_sets_cancel_at(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(make_sub(charge_at=charge_at))
        request_cancellation(
            FakeStripe,
            "sk_test_fake",
            snapshot,
            requested_at=charge_at - timedelta(hours=1),
        )
        _subscription_id, params = FakeSubscription.modify_calls[0]
        self.assertFalse(params["cancel_at_period_end"])
        self.assertEqual(params["cancel_at"], ts(datetime(2027, 3, 10, 12, tzinfo=UTC)))


class NoticeScheduleTest(unittest.TestCase):
    def test_un_schedule_has_d7_and_d3_reminders_with_day_before_deadline(self):
        # 2026-12-17：解約期限を課金日の前日にしたので、D-15「解約期限のお知らせ」はやめ、
        # D-7 と D-3 の課金予定のお知らせに期限（前日）を書く。
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(make_sub(charge_at=charge_at))
        notices = notice_schedule(snapshot)
        self.assertEqual(
            [n.kind for n in notices], ["charge_reminder", "charge_reminder_final"]
        )
        self.assertEqual(notices[0].scheduled_at, charge_at - timedelta(days=7))
        self.assertEqual(notices[1].scheduled_at, charge_at - timedelta(days=3))
        self.assertNotEqual(notices[0].notice_id, notices[1].notice_id)
        for notice in notices:
            self.assertEqual(notice.deadline, datetime(2027, 2, 9, 14, 59, 59, tzinfo=UTC))
        self.assertEqual(notices[0].email, "user@example.com")
        self.assertEqual(notices[0].amount_jpy, 880)

    def test_reshitoru_schedule_has_only_d7_reminder(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(
            make_sub(app=APP_RESHITORU, status="active", period_end=charge_at)
        )
        notices = notice_schedule(snapshot)
        self.assertEqual([n.kind for n in notices], ["charge_reminder"])
        self.assertEqual(notices[0].scheduled_at, charge_at - timedelta(days=7))
        self.assertEqual(notices[0].amount_jpy, 550)

    def test_due_and_upcoming_targets(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(make_sub(charge_at=charge_at))
        self.assertEqual(
            due_notice_targets([snapshot], now=charge_at - timedelta(days=15)), ()
        )
        due = due_notice_targets(
            [snapshot], now=charge_at - timedelta(days=7, hours=-1)
        )
        self.assertEqual([n.kind for n in due], ["charge_reminder"])
        due_d3 = due_notice_targets(
            [snapshot], now=charge_at - timedelta(days=3, hours=-1)
        )
        self.assertEqual(
            [n.kind for n in due_d3], ["charge_reminder", "charge_reminder_final"]
        )
        upcoming = upcoming_notice_targets(
            [snapshot],
            now=charge_at - timedelta(days=20),
            until=charge_at - timedelta(days=1),
        )
        self.assertEqual(len(upcoming), 2)
        self.assertEqual(due_notice_targets([snapshot], now=charge_at), ())

    def test_cancelled_before_charge_has_no_notices(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(
            make_sub(charge_at=charge_at, cancel_at_period_end=True)
        )
        self.assertEqual(notice_schedule(snapshot), ())

    def test_late_cancellation_still_gets_charge_reminder_only(self):
        charge_at = datetime(2027, 2, 10, 12, tzinfo=UTC)
        snapshot = subscription_snapshot(
            make_sub(
                charge_at=charge_at,
                cancel_at=datetime(2027, 3, 10, 12, tzinfo=UTC),
                metadata={
                    "app": APP_UN,
                    "interval": "month",
                    "user_email": "user@example.com",
                    "cancellation_requested_at": "2027-02-01T00:00:00+00:00",
                },
            )
        )
        notices = notice_schedule(snapshot)
        self.assertEqual(
            [n.kind for n in notices], ["charge_reminder", "charge_reminder_final"]
        )


if __name__ == "__main__":
    unittest.main()
