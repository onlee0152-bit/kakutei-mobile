"""アプリ別に異なる有料プラン（レシー撮る / UN）。

- レシー撮る: FREE（月30件）常設＋Standard転換で月1,000件。無料体験は無く、
  Standard申込時に即時課金。月額・年額とも最低期間は無く（2026-12-17 ONLEE 決定で
  月額の最低3か月をなくした）、解約申請はいつでもでき、支払い済み期間の末日に効力が生じる。
- UN: 申込時に決済手段を登録し、最初の1ヶ月（30日）無料のあと自動課金。
  課金日の前日（日本時間）までの解約で課金なし（2026-12-17 ONLEE 決定で
  2ヶ月無料・15日前期限から変更）。

このモジュールは次を一本化する。

- プラン定義（税込価格）と Checkout Session の組み立て
- Stripe サブスクリプション状態から会員かどうかを決める規則
- アプリ別の解約規則（UN: 課金日の前日まで／レシー撮るStandard:
  月額・年額とも いつでも申請可・期間末効力）
- 課金前通知（UN: D-7/D-3、レシー撮る: D-7）の予定計算
- Streamlit 画面へ出す最終確認・解約 UI（``st`` は呼び出し側から渡す）

Stripe SDK 自体は import しない。既存コードと同じく、呼び出し側が import 済みの
``stripe`` モジュールと Secrets から読んだキーを渡す。これにより単体テストでは
偽の Stripe オブジェクトだけを使い、実 API へは一切接続しない。

通知の「送信」は ``billing_notices.py`` が担う（メール送信・重複防止・日次
ジョブ）。ここでは対象抽出と ``BillingNotifier`` インターフェースを用意する。
"""
from __future__ import annotations

import calendar
import hashlib
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable, Mapping, Optional, Protocol, Sequence

try:  # Python 3.9+。無い環境でも固定 +09:00 で同じ結果にする。
    from zoneinfo import ZoneInfo

    JST = ZoneInfo("Asia/Tokyo")
except Exception:  # pragma: no cover - 実行環境差の保険
    JST = timezone(timedelta(hours=9), name="JST")

APP_RESHITORU = "reshitoru"
APP_UN = "un"
TRIAL_DAYS = 30  # UN のみ（2026-12-17 に 60日から変更）
RESHITORU_FREE_MONTHLY_LIMIT = 30
RESHITORU_PAID_MONTHLY_LIMIT = 1_000
# 月額の最低期間。2026-12-17 ONLEE 決定でなくした（それまでは3か月）。
# 0 のあいだは最低期間の文言・解約日の繰り延べは出ない。
RESHITORU_STANDARD_MINIMUM_MONTHS = 0
# UN の解約期限：課金日（日本時間）の何日前の終わりまでか。1 = 課金日の前日まで
# （2026-12-17 ONLEE 決定。それまでは課金日の15日前）。
CANCELLATION_DEADLINE_DAYS = 1  # UN のみ
CHARGE_REMINDER_DAYS = 7
# UN だけ、課金日の3日前にもう一度お知らせする（2026-12-17 ONLEE 決定）。
UN_FINAL_REMINDER_DAYS = 3

# trialing / active は会員。past_due はカード再試行中の猶予として会員を維持する。
MEMBER_STATUSES = ("trialing", "active", "past_due")
GRACE_STATUSES = ("past_due",)

_APP_ALIASES = {
    "reshitoru": APP_RESHITORU,
    "pro": APP_RESHITORU,
    "kakutei_pro": APP_RESHITORU,
    "kakutei-mobile": APP_RESHITORU,
    "un": APP_UN,
    "un_cashflow": APP_UN,
    "un-cashflow": APP_UN,
}


@dataclass(frozen=True)
class BillingPlan:
    app: str
    app_name: str
    interval: str  # "month" / "year"
    amount_jpy: int
    trial_days: int = 0
    monthly_receipt_limit: Optional[int] = None  # None は件数上限なし（UN）
    minimum_months: int = 0  # 最低期間（か月）。今はどのプランも 0

    @property
    def has_trial(self) -> bool:
        return self.trial_days > 0

    @property
    def plan_name(self) -> str:
        return "Standard" if self.app == APP_RESHITORU else "有料プラン"

    @property
    def interval_label(self) -> str:
        return "月額" if self.interval == "month" else "年額"

    @property
    def plan_label(self) -> str:
        return f"{self.interval_label}プラン"

    @property
    def price_label(self) -> str:
        return f"{self.interval_label} {self.amount_jpy:,}円（税込）"

    @property
    def product_name(self) -> str:
        if self.app == APP_RESHITORU:
            return f"{self.app_name} {self.plan_name}（{self.plan_label}）"
        return f"{self.app_name} {self.plan_label}"

    @property
    def price_secret_name(self) -> str:
        suffix = "MONTHLY" if self.interval == "month" else "YEARLY"
        return f"STRIPE_PRICE_{self.app.upper()}_{suffix}"


PLANS: Mapping[tuple[str, str], BillingPlan] = {
    (APP_RESHITORU, "month"): BillingPlan(
        APP_RESHITORU, "レシー撮る", "month", 550,
        monthly_receipt_limit=RESHITORU_PAID_MONTHLY_LIMIT,
        minimum_months=RESHITORU_STANDARD_MINIMUM_MONTHS,
    ),
    (APP_RESHITORU, "year"): BillingPlan(
        APP_RESHITORU, "レシー撮る", "year", 5_500,
        monthly_receipt_limit=RESHITORU_PAID_MONTHLY_LIMIT,
    ),
    (APP_UN, "month"): BillingPlan(
        APP_UN, "UN｜金持ちのキャッシュフロー", "month", 880, trial_days=TRIAL_DAYS
    ),
    (APP_UN, "year"): BillingPlan(
        APP_UN, "UN｜金持ちのキャッシュフロー", "year", 8_800, trial_days=TRIAL_DAYS
    ),
}


def normalize_app(value) -> str:
    return _APP_ALIASES.get(str(value or "").strip().lower(), "")


def get_plan(app: str, interval: str) -> BillingPlan:
    normalized_app = normalize_app(app)
    normalized_interval = str(interval or "").strip().lower()
    try:
        return PLANS[(normalized_app, normalized_interval)]
    except KeyError as exc:
        raise ValueError(f"未対応のプランです: app={app!r}, interval={interval!r}") from exc


def plans_for_app(app: str) -> tuple[BillingPlan, BillingPlan]:
    """画面表示順（年額、月額）で返す。"""
    return get_plan(app, "year"), get_plan(app, "month")


def yearly_discount_months(app: str) -> int:
    """年額が月額12か月分より何か月分安いか（レシー撮る2、UN2）。"""
    monthly = get_plan(app, "month").amount_jpy
    yearly = get_plan(app, "year").amount_jpy
    if monthly <= 0:
        return 0
    return max(0, (monthly * 12 - yearly) // monthly)


def _get(obj, key, default=None):
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        value = obj.get(key, default)
    else:
        value = getattr(obj, key, default)
    return default if value is None else value


def _text(value) -> str:
    return str(value or "").strip()


def _metadata(obj) -> dict[str, str]:
    raw = _get(obj, "metadata", {}) or {}
    if isinstance(raw, Mapping):
        return {str(k): str(v) for k, v in raw.items() if v is not None}
    # StripeObject は dict 的に読めることが多い。
    try:
        return {str(k): str(raw[k]) for k in raw.keys() if raw[k] is not None}
    except Exception:
        return {}


def parse_stripe_datetime(value) -> Optional[datetime]:
    """Stripe の epoch 秒 / ISO 文字列 / datetime を aware datetime にする。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    text = _text(value)
    if not text:
        return None
    if text.replace(".", "", 1).isdigit():
        return datetime.fromtimestamp(float(text), tz=timezone.utc)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def format_jst_date(value) -> str:
    parsed = parse_stripe_datetime(value)
    if parsed is None:
        return ""
    return parsed.astimezone(JST).strftime("%Y年%m月%d日")


def un_cancellation_deadline(charge_at: datetime) -> datetime:
    """UN の解約期限。課金日（日本時間）の前日の終わり（23:59:59）。

    この時刻まで（ちょうどを含む）に申請すれば、その課金は行われない。
    """
    local = charge_at.astimezone(JST)
    start_of_charge_day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start_of_charge_day - timedelta(
        days=CANCELLATION_DEADLINE_DAYS - 1, seconds=1
    )


def add_calendar_interval(value: datetime, interval: str, count: int = 1) -> datetime:
    """月額/年額の次回期間末を暦で加算する（月末はその月の末日に丸める）。"""
    if interval == "year":
        year = value.year + count
        month = value.month
    elif interval == "month":
        month_index = (value.year * 12 + value.month - 1) + count
        year, month_zero = divmod(month_index, 12)
        month = month_zero + 1
    else:
        raise ValueError(f"未対応の請求間隔です: {interval!r}")
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def subscription_items(subscription) -> list:
    items = _get(subscription, "items")
    if items is None:
        return []
    data = _get(items, "data")
    if data is None and isinstance(items, list):
        data = items
    return list(data or [])


def _item_price(item):
    return _get(item, "price") or _get(item, "plan")


def subscription_interval(subscription) -> str:
    metadata_interval = _metadata(subscription).get("interval", "").lower()
    if metadata_interval in ("month", "year"):
        return metadata_interval
    for item in subscription_items(subscription):
        price = _item_price(item)
        recurring = _get(price, "recurring")
        interval = _text(_get(recurring, "interval") or _get(price, "interval")).lower()
        if interval in ("month", "year"):
            return interval
    return ""


def subscription_amount_jpy(subscription) -> int:
    for item in subscription_items(subscription):
        price = _item_price(item)
        amount = _get(price, "unit_amount")
        if amount is None:
            amount = _get(price, "amount")
        try:
            if amount is not None:
                return int(amount)
        except (TypeError, ValueError):
            continue
    return 0


def subscription_price_ids(subscription) -> tuple[str, ...]:
    ids: list[str] = []
    for item in subscription_items(subscription):
        price = _item_price(item)
        price_id = price if isinstance(price, str) else _text(_get(price, "id"))
        if price_id and price_id not in ids:
            ids.append(price_id)
    return tuple(ids)


def subscription_product_ids(subscription) -> tuple[str, ...]:
    ids: list[str] = []
    for item in subscription_items(subscription):
        price = _item_price(item)
        product = _get(price, "product")
        product_id = product if isinstance(product, str) else _text(_get(product, "id"))
        if product_id and product_id not in ids:
            ids.append(product_id)
    return tuple(ids)


def status_is_member(status: str) -> bool:
    return _text(status).lower() in MEMBER_STATUSES


def status_is_grace(status: str) -> bool:
    return _text(status).lower() in GRACE_STATUSES


@dataclass(frozen=True)
class BillingSubscription:
    subscription_id: str = ""
    customer_id: str = ""
    email: str = ""
    app: str = ""
    interval: str = ""
    amount_jpy: int = 0
    status: str = ""
    started_at: Optional[datetime] = None
    current_period_start: Optional[datetime] = None
    current_period_end: Optional[datetime] = None
    trial_start: Optional[datetime] = None
    trial_end: Optional[datetime] = None
    cancel_at: Optional[datetime] = None
    cancel_at_period_end: bool = False
    cancellation_requested_at: Optional[datetime] = None
    metadata: Mapping[str, str] = field(default_factory=dict)

    @property
    def is_member(self) -> bool:
        return status_is_member(self.status)

    @property
    def is_grace(self) -> bool:
        return status_is_grace(self.status)

    @property
    def plan(self) -> Optional[BillingPlan]:
        try:
            return get_plan(self.app, self.interval)
        except ValueError:
            return None

    @property
    def plan_label(self) -> str:
        if self.interval == "year":
            return "年額プラン"
        if self.interval == "month":
            return "月額プラン"
        return "契約プラン"

    @property
    def next_charge_at(self) -> Optional[datetime]:
        """次回課金予定。無料期間中は trial_end、それ以外は期間末。"""
        if self.status == "trialing" and self.trial_end is not None:
            return self.trial_end
        return self.current_period_end

    @property
    def minimum_term_end(self) -> Optional[datetime]:
        """レシー撮るStandard月額の最低期間が終わる期間末日（最低期間 0 なら None）。"""
        plan = self.plan
        if (
            self.app != APP_RESHITORU
            or self.interval != "month"
            or self.started_at is None
            or plan is None
            or plan.minimum_months <= 0
        ):
            return None
        return add_calendar_interval(
            self.started_at, "month", plan.minimum_months
        )

    @property
    def cancellation_deadline(self) -> Optional[datetime]:
        """UN の解約期限。レシー撮るはいつでも申請できるため期限なし。"""
        if self.app == APP_RESHITORU:
            return None
        charge_at = self.next_charge_at
        if charge_at is None:
            return None
        return un_cancellation_deadline(charge_at)

    @property
    def cancellation_effective_at(self) -> Optional[datetime]:
        if self.cancel_at is not None:
            return self.cancel_at
        if self.cancel_at_period_end:
            return self.next_charge_at
        return None

    @property
    def cancellation_requested(self) -> bool:
        return bool(
            self.cancellation_requested_at
            or self.cancel_at
            or self.cancel_at_period_end
        )


def subscription_snapshot(
    subscription, *, email: str = "", customer_id: str = ""
) -> BillingSubscription:
    """Stripe Subscription（dict / SDK object）を判定用スナップショットにする。"""
    metadata = _metadata(subscription)
    items = subscription_items(subscription)
    first_item = items[0] if items else None

    def period_value(name: str):
        value = _get(subscription, name)
        if value is None and first_item is not None:
            value = _get(first_item, name)
        return parse_stripe_datetime(value)

    customer = _get(subscription, "customer")
    resolved_customer_id = _text(customer_id)
    customer_email = ""
    if isinstance(customer, str):
        resolved_customer_id = resolved_customer_id or customer
    elif customer is not None:
        resolved_customer_id = resolved_customer_id or _text(_get(customer, "id"))
        customer_email = _text(_get(customer, "email")).lower()

    return BillingSubscription(
        subscription_id=_text(_get(subscription, "id")),
        customer_id=resolved_customer_id,
        email=(
            _text(email).lower()
            or _text(metadata.get("user_email") or metadata.get("email")).lower()
            or customer_email
        ),
        app=normalize_app(metadata.get("app")),
        interval=subscription_interval(subscription),
        amount_jpy=subscription_amount_jpy(subscription),
        status=_text(_get(subscription, "status")).lower(),
        started_at=(
            parse_stripe_datetime(metadata.get("subscription_started_at"))
            or parse_stripe_datetime(_get(subscription, "start_date"))
            or parse_stripe_datetime(_get(subscription, "created"))
            or parse_stripe_datetime(_get(subscription, "billing_cycle_anchor"))
        ),
        current_period_start=period_value("current_period_start"),
        current_period_end=period_value("current_period_end"),
        trial_start=parse_stripe_datetime(_get(subscription, "trial_start")),
        trial_end=parse_stripe_datetime(_get(subscription, "trial_end")),
        cancel_at=parse_stripe_datetime(_get(subscription, "cancel_at")),
        cancel_at_period_end=bool(_get(subscription, "cancel_at_period_end", False)),
        cancellation_requested_at=parse_stripe_datetime(
            metadata.get("cancellation_requested_at")
        ),
        metadata=metadata,
    )


def _subscription_matches_app(
    subscription,
    snapshot: BillingSubscription,
    *,
    app: str,
    price_ids: Sequence[str] = (),
    product_ids: Sequence[str] = (),
) -> bool:
    """アプリ別に契約を切り分ける。

    新方式の契約は metadata.app で判定する。price_data を都度作るため price id は
    契約ごとに変わり得るので、metadata が合う契約を旧 price/product 絞り込みで
    落としてはいけない。metadata が無い旧契約だけ、設定済み ID との一致で拾う。
    """
    wanted_app = normalize_app(app)
    if not wanted_app:
        return True
    if snapshot.app:
        return snapshot.app == wanted_app
    wanted_prices = {_text(v) for v in price_ids if _text(v)}
    wanted_products = {_text(v) for v in product_ids if _text(v)}
    if not wanted_prices and not wanted_products:
        return False
    return bool(
        wanted_prices.intersection(subscription_price_ids(subscription))
        or wanted_products.intersection(subscription_product_ids(subscription))
    )


def choose_billing_subscription(
    subscriptions: Iterable,
    *,
    app: str,
    email: str = "",
    customer_id: str = "",
    price_ids: Sequence[str] = (),
    product_ids: Sequence[str] = (),
) -> Optional[BillingSubscription]:
    """対象アプリの契約を1件選ぶ。active/trialing > past_due > その他。"""
    candidates: list[BillingSubscription] = []
    for raw in subscriptions or []:
        snapshot = (
            raw
            if isinstance(raw, BillingSubscription)
            else subscription_snapshot(raw, email=email, customer_id=customer_id)
        )
        if _subscription_matches_app(
            raw,
            snapshot,
            app=app,
            price_ids=price_ids,
            product_ids=product_ids,
        ):
            candidates.append(snapshot)
    if not candidates:
        return None

    def priority(snapshot: BillingSubscription) -> tuple[int, int, float]:
        if snapshot.status in ("trialing", "active"):
            rank = 0
        elif snapshot.status == "past_due":
            rank = 1
        elif snapshot.status in ("incomplete", "unpaid", "paused"):
            rank = 2
        else:
            rank = 3
        # 解約予約のない契約を優先し、同順位では次回課金が遅いものを採る。
        charge_at = snapshot.next_charge_at
        charge_ts = charge_at.timestamp() if charge_at else 0
        return rank, 1 if snapshot.cancellation_requested else 0, -charge_ts

    return sorted(candidates, key=priority)[0]


def _list_data(result) -> list:
    data = _get(result, "data")
    if data is None and isinstance(result, list):
        return list(result)
    return list(data or [])


def lookup_billing_subscription(
    stripe_module,
    api_key: str,
    *,
    app: str,
    email: str = "",
    customer_id: str = "",
    price_ids: Sequence[str] = (),
    product_ids: Sequence[str] = (),
    customer_limit: int = 20,
    subscription_limit: int = 20,
) -> Optional[BillingSubscription]:
    """Stripe から対象アプリの契約を引く。

    Supabase プロフィール等に保存済みの ``customer_id`` があればそれを優先し、
    無ければメールアドレスで Customer を検索する。API 例外は呼び出し側へ送出する。
    """
    normalized_email = _text(email).lower()
    if stripe_module is None or not api_key or not (customer_id or normalized_email):
        return None
    stripe_module.api_key = api_key

    customer_ids: list[str] = []
    if _text(customer_id):
        customer_ids.append(_text(customer_id))
    else:
        customers = stripe_module.Customer.list(
            email=normalized_email, limit=customer_limit
        )
        for customer in _list_data(customers):
            found_id = _text(_get(customer, "id"))
            if found_id and found_id not in customer_ids:
                customer_ids.append(found_id)

    snapshots: list[BillingSubscription] = []
    for found_customer_id in customer_ids:
        result = stripe_module.Subscription.list(
            customer=found_customer_id,
            status="all",
            limit=subscription_limit,
        )
        for raw in _list_data(result):
            snapshot = subscription_snapshot(
                raw, email=normalized_email, customer_id=found_customer_id
            )
            if _subscription_matches_app(
                raw,
                snapshot,
                app=app,
                price_ids=price_ids,
                product_ids=product_ids,
            ):
                if not snapshot.app:
                    # metadata の無い旧契約は、ID 一致で拾った時点で対象アプリとして扱う。
                    snapshot = replace(snapshot, app=normalize_app(app))
                snapshots.append(snapshot)
    return choose_billing_subscription(snapshots, app=app, email=normalized_email)


def price_id_for_plan(
    plan: BillingPlan, get_secret: Optional[Callable[[str], str]] = None
) -> str:
    """Secrets に事前作成済み Price ID があればそれを優先する。"""
    if get_secret is None:
        return ""
    try:
        return _text(get_secret(plan.price_secret_name))
    except Exception:
        return ""


def configured_price_ids(
    app: str, get_secret: Optional[Callable[[str], str]] = None
) -> tuple[str, ...]:
    """対象アプリ用に Secrets 設定された Price ID だけを返す。

    metadata の無い旧契約を拾う場合も、もう一方のアプリの Price ID では
    会員にしないための絞り込みに使う。
    """
    ids: list[str] = []
    for plan in plans_for_app(app):
        price_id = price_id_for_plan(plan, get_secret)
        if price_id and price_id not in ids:
            ids.append(price_id)
    return tuple(ids)


def checkout_success_url(app_url: str, app: str) -> str:
    base = _text(app_url).rstrip("/")
    return (
        f"{base}/?checkout=success&billing_app={normalize_app(app)}"
        "&session_id={CHECKOUT_SESSION_ID}"
    )


def checkout_cancel_url(app_url: str, app: str) -> str:
    base = _text(app_url).rstrip("/")
    return f"{base}/?checkout=cancel&billing_app={normalize_app(app)}"


def build_checkout_params(
    plan: BillingPlan,
    *,
    email: str,
    app_url: str,
    price_id: str = "",
    user_id: str = "",
) -> dict:
    """Stripe Checkout Session(mode=subscription) のパラメータを作る。

    ``price_id`` が無ければ price_data をインライン定義するため、Stripe
    ダッシュボードで Product / Price を事前作成しなくても開始できる。
    税込表示のため price_data には ``tax_behavior="inclusive"`` を付ける。
    """
    normalized_email = _text(email).lower()
    if not normalized_email or "@" not in normalized_email:
        raise ValueError("Checkout にはログイン中のメールアドレスが必要です。")
    if not _text(app_url):
        raise ValueError("Checkout の戻り先 URL が必要です。")

    metadata = {
        "app": plan.app,
        "interval": plan.interval,
        "user_email": normalized_email,
        "billing_terms": (
            "trial_30d_cancel_by_day_before"
            if plan.has_trial
            else (
                "standard_monthly_minimum_3_months_cancel_anytime"
                if plan.minimum_months
                else f"standard_{plan.interval}ly_cancel_at_period_end"
            )
        ),
    }
    if _text(user_id):
        metadata["user_id"] = _text(user_id)

    if _text(price_id):
        line_item = {"price": _text(price_id), "quantity": 1}
    else:
        line_item = {
            "price_data": {
                "currency": "jpy",
                "unit_amount": plan.amount_jpy,
                "tax_behavior": "inclusive",
                "recurring": {"interval": plan.interval},
                "product_data": {
                    "name": plan.product_name,
                    "metadata": {"app": plan.app, "interval": plan.interval},
                },
            },
            "quantity": 1,
        }

    return {
        "mode": "subscription",
        "payment_method_types": ["card"],
        "payment_method_collection": "always",
        "customer_email": normalized_email,
        "line_items": [line_item],
        "subscription_data": {
            **({"trial_period_days": plan.trial_days} if plan.has_trial else {}),
            "metadata": dict(metadata),
        },
        "metadata": dict(metadata),
        "success_url": checkout_success_url(app_url, plan.app),
        "cancel_url": checkout_cancel_url(app_url, plan.app),
        "locale": "ja",
    }


@dataclass(frozen=True)
class CheckoutSessionResult:
    session_id: str
    url: str


def create_checkout_session(
    stripe_module,
    api_key: str,
    plan: BillingPlan,
    *,
    email: str,
    app_url: str,
    price_id: str = "",
    user_id: str = "",
    idempotency_key: str = "",
) -> CheckoutSessionResult:
    if stripe_module is None or not api_key:
        raise RuntimeError("Stripe の設定が完了していません。")
    params = build_checkout_params(
        plan,
        email=email,
        app_url=app_url,
        price_id=price_id,
        user_id=user_id,
    )
    stripe_module.api_key = api_key
    kwargs = dict(params)
    if _text(idempotency_key):
        kwargs["idempotency_key"] = _text(idempotency_key)
    session = stripe_module.checkout.Session.create(**kwargs)
    url = _text(_get(session, "url"))
    if not url:
        raise RuntimeError("Stripe Checkout の URL を取得できませんでした。")
    return CheckoutSessionResult(session_id=_text(_get(session, "id")), url=url)


def _add_months(dt: datetime, months: int) -> datetime:
    """月末を丸めながら月を加算する（次回課金日の目安表示用）。"""
    month_index = dt.year * 12 + (dt.month - 1) + months
    year, month = divmod(month_index, 12)
    month += 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def confirmation_lines(
    plan: BillingPlan, *, start_at: Optional[datetime] = None
) -> tuple[str, ...]:
    """Checkout へ送る直前に画面へ出す最終確認文（特商法対応）。アプリ別。"""
    renewal = "毎月" if plan.interval == "month" else "毎年"
    if plan.app == APP_RESHITORU:
        lines = [
            f"プラン：{plan.app_name} {plan.plan_name} {plan.price_label}",
            (
                f"FREEは月{RESHITORU_FREE_MONTHLY_LIMIT}件まで（決済手段の登録は不要）。"
                f"Standardでは月{RESHITORU_PAID_MONTHLY_LIMIT:,}件まで読み取れます。"
            ),
            "無料体験はありません。お申し込み時に、クレジットカード等の決済手段を登録していただきます。",
        ]
        if start_at is not None:
            lines.append(
                f"初回料金 {plan.amount_jpy:,}円（税込）は、お申し込み時（{format_jst_date(start_at)}）に課金されます。"
            )
        else:
            lines.append(
                f"初回料金 {plan.amount_jpy:,}円（税込）は、お申し込み時に課金されます。"
            )
        if start_at is not None:
            next_charge = _add_months(start_at, 1 if plan.interval == "month" else 12)
            lines.append(
                f"次回課金日は {format_jst_date(next_charge)} の予定です"
                f"（以後{renewal}、同じ料金で自動更新・自動課金されます）。"
            )
        else:
            lines.append(f"以後は{renewal}、同じ料金で自動更新・自動課金されます。")
        if plan.minimum_months:
            lines.append(
                f"Standard月額プランは最低{plan.minimum_months}か月分の課金となります。"
                "解約はいつでも申請できますが、契約開始から3か月以内に申請した場合は、"
                "3か月目の期間末日に解約の効力が生じ、それまでの更新課金が行われます。"
                "3か月経過後の解約は、支払い済み期間の末日に効力が生じます。"
            )
        else:
            lines.append(
                "解約はいつでも申請できます。解約の効力は、支払い済み期間の末日に生じます。"
            )
        lines.append(
            f"当社は更新課金日の{CHARGE_REMINDER_DAYS}日前に、課金予定をお知らせします。"
        )
        lines.append(
            "解約手続き：ログイン後「アカウント・設定」内の契約管理"
            "から解約を申請できます（メールや電話での解約手続きは不要です）。"
        )
        lines.append(
            "決済事業者：Stripe（Stripe Japan株式会社）の決済システムを利用します。"
            "クレジットカード等の決済手段は Stripe の安全な決済画面で登録され、"
            "当社がカード番号を保持することはありません。"
        )
        return tuple(lines)

    lines = [
        f"プラン：{plan.app_name} {plan.price_label}",
        "お申し込み時に、クレジットカード等の決済手段を登録していただきます。",
        f"最初の1ヶ月間（{plan.trial_days}日間）は無料です。無料期間中の課金はありません。",
    ]
    if start_at is not None:
        first_charge = start_at + timedelta(days=plan.trial_days)
        deadline = un_cancellation_deadline(first_charge)
        lines.append(
            f"無料期間の終了日（初回課金日）は {format_jst_date(first_charge)} です。"
            f"その日に {plan.amount_jpy:,}円（税込）が自動で課金されます。"
        )
        lines.append(
            f"初回課金を止める解約期限は {format_jst_date(deadline)} です。"
        )
    else:
        lines.append(
            "無料期間の終了日（課金日）に、選択したプランの料金が"
            "登録された決済手段へ自動で課金されます。"
        )
    if start_at is not None:
        _first = start_at + timedelta(days=plan.trial_days)
        _next = _add_months(_first, 1 if plan.interval == "month" else 12)
        lines.append(
            f"次回課金日（2回目の課金）は {format_jst_date(_next)} の予定です。"
        )
    lines.extend(
        [
            f"以後は{renewal}、同じ料金で自動更新・自動課金されます。",
            (
                "解約は課金日の前日までに申請してください。"
                "期限までに申請すれば、その課金は行われません。"
            ),
            (
                "課金日の当日に解約を申請した場合は、"
                "その課金が行われたうえで、その課金に対応する期間の末日に"
                "解約の効力が生じます。"
            ),
            (
                f"当社は課金日の{CHARGE_REMINDER_DAYS}日前と{UN_FINAL_REMINDER_DAYS}日前に、"
                "課金予定をお知らせします。"
            ),
            (
                "解約手続き：ログイン後「アカウント・設定」内の契約管理"
                "から解約を申請できます（メールや電話での解約手続きは不要です）。"
            ),
            (
                "決済事業者：Stripe（Stripe Japan株式会社）の決済システムを利用します。"
                "クレジットカード等の決済手段は Stripe の安全な決済画面で登録され、"
                "当社がカード番号を保持することはありません。"
            ),
        ]
    )
    return tuple(lines)


@dataclass(frozen=True)
class CancellationDecision:
    action: str  # "cancel_at_period_end" / "cancel_at"
    requested_at: datetime
    next_charge_at: datetime
    deadline: datetime
    effective_at: datetime
    next_charge_will_occur: bool
    app: str = ""
    interval: str = ""
    minimum_term_end: Optional[datetime] = None

    @property
    def before_deadline(self) -> bool:
        return not self.next_charge_will_occur

    def message(self) -> str:
        if self.app == APP_RESHITORU:
            if self.minimum_term_end is not None and self.next_charge_will_occur:
                return (
                    "Standard月額プランは最低3か月分の課金となります。"
                    f"解約申請を受け付け、{format_jst_date(self.effective_at)}"
                    "（3か月目の期間末日）に解約の効力が生じます。"
                    "それまでの更新課金は行われ、効力発生まではご利用いただけます。"
                )
            return (
                f"{format_jst_date(self.next_charge_at)} の更新課金は行われず、"
                f"{format_jst_date(self.effective_at)}（支払い済み期間の末日）に"
                "解約の効力が生じます。効力発生まではご利用いただけます。"
            )
        if self.next_charge_will_occur:
            return (
                f"解約期限（{format_jst_date(self.deadline)}）を過ぎているため、"
                f"{format_jst_date(self.next_charge_at)} の課金が行われたうえで、"
                f"{format_jst_date(self.effective_at)} に解約の効力が生じます。"
                "効力発生まではご利用いただけます。"
            )
        return (
            f"{format_jst_date(self.next_charge_at)} の課金は行われず、"
            f"{format_jst_date(self.effective_at)} に解約の効力が生じます。"
            "効力発生まではご利用いただけます。"
        )


def cancellation_decision(
    subscription: BillingSubscription,
    *,
    requested_at: Optional[datetime] = None,
) -> CancellationDecision:
    """解約申請時刻から、Stripe へ設定すべき解約方法を決める。

    - レシー撮るStandard（月額・年額）: いつでも ``cancel_at_period_end``
      （最低期間を設けたときだけ、効力日を最低期間の期間末まで繰り延べる。
      2026-12-17 以降は最低期間 0）
    - UN・課金日の前日（日本時間、期限ちょうどを含む）まで: ``cancel_at_period_end``
      （無料期間中なら trial_end、課金後なら current_period_end で終了し、
      次回課金は発生しない）
    - 期限後: 次回課金は実行し、その課金に対応する期間末を ``cancel_at`` にする
    """
    requested = requested_at or datetime.now(timezone.utc)
    if requested.tzinfo is None:
        requested = requested.replace(tzinfo=timezone.utc)
    charge_at = subscription.next_charge_at
    if charge_at is None:
        raise ValueError("次回課金日を取得できないため、解約期限を計算できません。")
    if subscription.interval not in ("month", "year"):
        raise ValueError("請求間隔を取得できないため、解約効力日を計算できません。")
    if subscription.app == APP_RESHITORU:
        minimum_term_end = subscription.minimum_term_end
        effective_at = max(charge_at, minimum_term_end or charge_at)
        # past_due 等で期間末が過去日になっている場合は、Stripe に過去日を
        # cancel_at として渡せないため、次の期間末まで進める。
        while effective_at <= requested:
            effective_at = add_calendar_interval(
                effective_at, subscription.interval
            )
        next_charge_will_occur = effective_at > charge_at
        return CancellationDecision(
            action="cancel_at" if next_charge_will_occur else "cancel_at_period_end",
            requested_at=requested,
            next_charge_at=charge_at,
            # deadline は「申請期限なし」を表すため、最低期間末（年額は期間末）。
            deadline=minimum_term_end or charge_at,
            effective_at=effective_at,
            next_charge_will_occur=next_charge_will_occur,
            app=subscription.app,
            interval=subscription.interval,
            minimum_term_end=minimum_term_end,
        )
    deadline = un_cancellation_deadline(charge_at)
    if requested <= deadline:
        return CancellationDecision(
            action="cancel_at_period_end",
            requested_at=requested,
            next_charge_at=charge_at,
            deadline=deadline,
            effective_at=charge_at,
            next_charge_will_occur=False,
            app=subscription.app,
            interval=subscription.interval,
        )
    # すでに課金日を過ぎた past_due 等では、過去日を cancel_at にできない。
    # その場合は申請時点から1期間後を効力日として扱う。
    base = charge_at if charge_at > requested else requested
    effective_at = add_calendar_interval(base, subscription.interval)
    return CancellationDecision(
        action="cancel_at",
        requested_at=requested,
        next_charge_at=charge_at,
        deadline=deadline,
        effective_at=effective_at,
        next_charge_will_occur=True,
        app=subscription.app,
        interval=subscription.interval,
    )


def request_cancellation(
    stripe_module,
    api_key: str,
    subscription: BillingSubscription,
    *,
    requested_at: Optional[datetime] = None,
) -> CancellationDecision:
    """Stripe へ解約予約を設定し、申請時刻を metadata に記録する。"""
    if stripe_module is None or not api_key:
        raise RuntimeError("Stripe の設定が完了していません。")
    if not subscription.subscription_id:
        raise ValueError("Stripe サブスクリプション ID がありません。")
    decision = cancellation_decision(subscription, requested_at=requested_at)
    metadata = dict(subscription.metadata)
    metadata.update(
        {
            "app": subscription.app or metadata.get("app", ""),
            "interval": subscription.interval or metadata.get("interval", ""),
            "user_email": subscription.email or metadata.get("user_email", ""),
            "cancellation_requested_at": decision.requested_at.astimezone(
                timezone.utc
            ).isoformat(),
            "cancellation_effective_at": decision.effective_at.astimezone(
                timezone.utc
            ).isoformat(),
            "cancellation_next_charge": (
                "will_occur" if decision.next_charge_will_occur else "will_not_occur"
            ),
        }
    )
    # 空文字 metadata は Stripe 側でキー削除になるため送らない。
    metadata = {k: v for k, v in metadata.items() if _text(v)}
    params: dict = {"metadata": metadata}
    if decision.action == "cancel_at_period_end":
        params["cancel_at_period_end"] = True
    else:
        params["cancel_at"] = int(decision.effective_at.timestamp())
        params["cancel_at_period_end"] = False
    stripe_module.api_key = api_key
    stripe_module.Subscription.modify(subscription.subscription_id, **params)
    return decision


@dataclass(frozen=True)
class BillingNotice:
    notice_id: str
    kind: str  # "cancellation_deadline" / "charge_reminder" / "charge_reminder_final"（UN D-3）
    scheduled_at: datetime
    charge_at: datetime
    deadline: datetime
    subscription_id: str = ""
    customer_id: str = ""
    email: str = ""
    app: str = ""
    interval: str = ""
    amount_jpy: int = 0
    # 文面用。status="trialing" なら初回課金の案内、レシー撮る月額は
    # minimum_term_end まで解約しても更新課金が続く旨を書く。
    status: str = ""
    minimum_term_end: Optional[datetime] = None

    @property
    def title(self) -> str:
        if self.kind == "cancellation_deadline":
            return "解約期限のお知らせ"
        return "課金予定のお知らせ"


class BillingNotifier(Protocol):
    """通知送信の差し込み口。実送信は billing_notices.SmtpNotifier。"""

    def send(self, notice: BillingNotice) -> None:
        ...


def notice_schedule(subscription: BillingSubscription) -> tuple[BillingNotice, ...]:
    """1契約分の課金前通知予定（レシー撮る: D-7、UN: D-7 と D-3）を返す。"""
    if not subscription.is_member:
        return ()
    charge_at = subscription.next_charge_at
    if charge_at is None:
        return ()
    deadline = un_cancellation_deadline(charge_at)  # レシー撮るの文面では使わない
    effective_at = subscription.cancellation_effective_at
    if effective_at is not None and effective_at <= charge_at:
        return ()

    notices: list[BillingNotice] = []
    # 両アプリとも課金日の D-7 リマインダーを出し、UN は D-3 にも同じ案内を
    # もう一度出す。UN の解約期限は課金日の前日なので、どちらにも期限を書く
    # （2026-12-17 に UN の D-15「解約期限のお知らせ」をやめ、D-3 を足した）。
    # 次回課金が発生する解約（期限後申請）でも課金リマインダーは出す。
    notices.append(
        _make_notice(
            subscription,
            "charge_reminder",
            charge_at - timedelta(days=CHARGE_REMINDER_DAYS),
            charge_at,
            deadline,
        )
    )
    if subscription.app != APP_RESHITORU:
        # kind を分けて、D-7 と同じ通知 ID（送信済み扱い）にならないようにする。
        notices.append(
            _make_notice(
                subscription,
                "charge_reminder_final",
                charge_at - timedelta(days=UN_FINAL_REMINDER_DAYS),
                charge_at,
                deadline,
            )
        )
    return tuple(notices)


def _make_notice(
    subscription: BillingSubscription,
    kind: str,
    scheduled_at: datetime,
    charge_at: datetime,
    deadline: datetime,
) -> BillingNotice:
    seed = "|".join(
        [
            subscription.subscription_id,
            subscription.customer_id,
            subscription.email,
            kind,
            str(int(charge_at.timestamp())),
        ]
    )
    notice_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
    return BillingNotice(
        notice_id=notice_id,
        kind=kind,
        scheduled_at=scheduled_at,
        charge_at=charge_at,
        deadline=deadline,
        subscription_id=subscription.subscription_id,
        customer_id=subscription.customer_id,
        email=subscription.email,
        app=subscription.app,
        interval=subscription.interval,
        amount_jpy=subscription.amount_jpy
        or (subscription.plan.amount_jpy if subscription.plan else 0),
        status=subscription.status,
        minimum_term_end=subscription.minimum_term_end,
    )


def _as_snapshot(value) -> BillingSubscription:
    if isinstance(value, BillingSubscription):
        return value
    return subscription_snapshot(value)


def upcoming_notice_targets(
    subscriptions: Iterable,
    *,
    now: Optional[datetime] = None,
    until: Optional[datetime] = None,
) -> tuple[BillingNotice, ...]:
    """``now`` から ``until``（既定は30日後）までに予定された通知対象。"""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    end = until or (current + timedelta(days=30))
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    targets = [
        notice
        for subscription in subscriptions or []
        for notice in notice_schedule(_as_snapshot(subscription))
        if current <= notice.scheduled_at <= end
    ]
    return tuple(sorted(targets, key=lambda n: (n.scheduled_at, n.email, n.kind)))


def due_notice_targets(
    subscriptions: Iterable,
    *,
    now: Optional[datetime] = None,
) -> tuple[BillingNotice, ...]:
    """送信時刻を過ぎ、まだ課金日前の通知対象。

    定期ジョブが遅れても課金前なら拾えるよう、予定時刻を過ぎたものは
    課金日まで対象に残す。同じ対象が複数回返り得るため、送信側は
    ``notice_id`` で重複送信を防ぐこと。
    """
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    targets = [
        notice
        for subscription in subscriptions or []
        for notice in notice_schedule(_as_snapshot(subscription))
        if notice.scheduled_at <= current < notice.charge_at
    ]
    return tuple(sorted(targets, key=lambda n: (n.scheduled_at, n.email, n.kind)))


def membership_status_label(subscription: Optional[BillingSubscription], app: str) -> str:
    """画面表示用の会員状態ラベル。"""
    plan_name = "レシー撮る" if normalize_app(app) == APP_RESHITORU else "UN"
    if subscription is None or not subscription.is_member:
        return "FREE" if normalize_app(app) == APP_RESHITORU else "無料プラン"
    if subscription.status == "trialing" and normalize_app(app) != APP_RESHITORU:
        return f"{plan_name} メンバーシップ無料期間中（{subscription.plan_label}）"
    if subscription.is_grace:
        return f"{plan_name} メンバーシップお支払い確認中（猶予期間・{subscription.plan_label}）"
    if normalize_app(app) == APP_RESHITORU:
        return (
            f"{plan_name} Standard有効中"
            f"（{subscription.plan_label}・月{RESHITORU_PAID_MONTHLY_LIMIT:,}件まで）"
        )
    return f"{plan_name} メンバーシップ有効中（{subscription.plan_label}）"


# ==========================================
# Streamlit UI（st は呼び出し側から渡す）
# ==========================================
def render_checkout_offer(
    st,
    *,
    stripe_module,
    api_key: str,
    app: str,
    email: str,
    app_url: str,
    get_secret: Optional[Callable[[str], str]] = None,
    key_prefix: str,
    title: str = "",
) -> None:
    """プラン選択 → 最終確認 → Stripe Checkout への導線を表示する。"""
    plans = plans_for_app(app)
    is_reshitoru = normalize_app(app) == APP_RESHITORU
    if title:
        st.markdown(f"**{title}**")
    if is_reshitoru:
        st.markdown(
            f"FREE：月{RESHITORU_FREE_MONTHLY_LIMIT}件まで"
            "（決済手段の登録は不要）　／　"
            f"Standard：月{RESHITORU_PAID_MONTHLY_LIMIT:,}件まで"
            f"（月額 {get_plan(app, 'month').amount_jpy:,}円・"
            f"年額 {get_plan(app, 'year').amount_jpy:,}円／税込）"
        )
    labels = {
        plan.interval: (
            f"{plan.price_label}"
            + (
                f"（{yearly_discount_months(app)}ヶ月分お得）"
                if plan.interval == "year" and yearly_discount_months(app)
                else ""
            )
        )
        for plan in plans
    }
    selected_interval = st.radio(
        "プランを選択してください",
        [plan.interval for plan in plans],
        # 高い年額を初期選択にしない（検収34）。月額を既定にする。
        index=[plan.interval for plan in plans].index("month"),
        format_func=lambda interval: labels[interval],
        horizontal=True,
        key=f"{key_prefix}_plan",
    )
    plan = get_plan(app, selected_interval)
    st.markdown("**お申し込み前の最終確認**")
    for line in confirmation_lines(plan, start_at=datetime.now(JST)):
        st.markdown(f"- {line}")
    confirmed = st.checkbox(
        (
            (
                "上記の料金・月1,000件までの上限・自動更新・最低3か月分の課金を含む解約条件を確認しました"
                if plan.minimum_months
                else "上記の料金・月1,000件までの上限・自動更新・解約条件（期間末まで利用可）を確認しました"
            )
            if is_reshitoru
            else "上記の料金・無料期間・自動課金・解約期限を確認しました"
        ),
        key=f"{key_prefix}_confirmed",
    )
    checkout_state_key = f"{key_prefix}_checkout"
    can_start = bool(confirmed and email and api_key and stripe_module is not None)
    if st.button(
        (
            "決済手段を登録してStandardをはじめる"
            if is_reshitoru
            else "決済手段を登録して1ヶ月無料ではじめる"
        ),
        key=f"{key_prefix}_start",
        type="primary",
        width="stretch",
        disabled=not can_start,
    ):
        try:
            result = create_checkout_session(
                stripe_module,
                api_key,
                plan,
                email=email,
                app_url=app_url,
                price_id=price_id_for_plan(plan, get_secret),
            )
        except Exception:
            st.error(
                "決済画面を準備できませんでした。時間をおいて、もう一度お試しください。"
            )
        else:
            st.session_state[checkout_state_key] = {
                "interval": plan.interval,
                "url": result.url,
                "session_id": result.session_id,
            }
    state = st.session_state.get(checkout_state_key)
    if isinstance(state, Mapping) and state.get("interval") == plan.interval and state.get("url"):
        st.link_button(
            "Stripeの安全な決済画面へ進む",
            str(state["url"]),
            width="stretch",
        )
        st.caption(
            "決済画面でお申し込みが完了すると、初回料金が課金され、"
            f"月{RESHITORU_PAID_MONTHLY_LIMIT:,}件まで読み取れるようになります。"
            if is_reshitoru
            else "決済画面で決済手段を登録すると、最初の1ヶ月間は無料でご利用いただけます。"
        )
    elif not email:
        st.caption("お申し込みには、先にアカウント登録・ログインが必要です。")
    elif not api_key or stripe_module is None:
        st.caption("決済の準備中です。準備が整い次第、こちらからお申し込みいただけます。")


def render_cancellation_controls(
    st,
    *,
    stripe_module,
    api_key: str,
    subscription: Optional[BillingSubscription],
    key_prefix: str,
    on_cancelled: Optional[Callable[[CancellationDecision], None]] = None,
) -> None:
    """契約中ユーザー向けに、次回課金・解約期限・解約申請を表示する。"""
    if subscription is None or not subscription.is_member:
        return
    charge_at = subscription.next_charge_at
    deadline = subscription.cancellation_deadline
    if subscription.is_grace:
        st.warning(
            "お支払いを確認中です。決済手段をご確認ください。"
            "確認が取れるまでの間、会員機能はそのままご利用いただけます。"
        )
    if charge_at is not None:
        if subscription.app == APP_RESHITORU:
            minimum_end = subscription.minimum_term_end
            if subscription.interval == "month" and minimum_end is not None:
                minimum_note = (
                    f" ／ 最低3か月分の課金期間は {format_jst_date(minimum_end)} までです。"
                )
                st.caption(
                    f"次回更新課金予定日：{format_jst_date(charge_at)}"
                    + minimum_note
                    + " 解約はいつでも申請できます。"
                )
            else:
                st.caption(
                    f"次回更新課金予定日：{format_jst_date(charge_at)}"
                    " ／ 解約はいつでも申請でき、支払い済み期間の末日に効力が生じます。"
                )
        else:
            st.caption(
                f"次回課金予定日：{format_jst_date(charge_at)}"
                + (
                    f" ／ 解約期限：{format_jst_date(deadline)}"
                    if deadline is not None
                    else ""
                )
            )
    prior_decision = st.session_state.get(f"{key_prefix}_cancel_decision")
    if prior_decision is not None and not subscription.cancellation_requested:
        st.info(prior_decision.message())
        return
    if subscription.cancellation_requested:
        effective_at = subscription.cancellation_effective_at
        requested_at = subscription.cancellation_requested_at
        message = "解約申請を受け付けています。"
        if requested_at is not None:
            message += f"申請日時：{format_jst_date(requested_at)}。"
        if effective_at is not None:
            message += f"解約の効力発生日：{format_jst_date(effective_at)}。"
        if charge_at is not None and effective_at is not None and effective_at > charge_at:
            message += f"{format_jst_date(charge_at)} の課金が行われたうえで終了します。"
        elif charge_at is not None:
            message += f"{format_jst_date(charge_at)} の課金は行われません。"
        st.info(message)
        return
    if charge_at is None or (
        deadline is None and subscription.app != APP_RESHITORU
    ):
        st.caption("契約情報を取得できないため、解約手続きを表示できません。")
        return

    preview = cancellation_decision(subscription)
    st.caption(preview.message())
    confirmed = st.checkbox(
        "上記の解約条件を確認しました",
        key=f"{key_prefix}_cancel_confirmed",
    )
    if st.button(
        "解約を申請する",
        key=f"{key_prefix}_cancel",
        width="stretch",
        disabled=not (confirmed and api_key and stripe_module is not None),
    ):
        try:
            decision = request_cancellation(stripe_module, api_key, subscription)
        except Exception:
            st.error("解約申請を受け付けられませんでした。時間をおいて、もう一度お試しください。")
        else:
            st.session_state[f"{key_prefix}_cancel_decision"] = decision
            st.success(decision.message())
            if on_cancelled is not None:
                on_cancelled(decision)
