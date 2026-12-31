"""友達紹介（招待）と無料枠の計算をまとめた純粋モジュール。

レシー撮ると UN（金持ちのキャッシュフロー）の両方から使うが、紹介の特典は
アプリごとに分かれる（2026-12-11 決定）。

- 1日の無料枠: 日本時間（JST）の「今日」に登録した件数で数える。日付が変われば 0 に戻る。
- 月の無料枠（レシー撮る FREE）: 日本時間（JST）の「今月」に登録した件数で数える（月30件）。
  月が変われば 0 に戻る。月末にまとめて撮っても枠に当たらないようにするための形。
- 友達紹介（アプリ別）:
  * レシー撮る: 招待した人とされた人の両方に Standard 1ヶ月（30日・月1,000件）を無料で
    開放する。確定条件は「招待された人が最初のレシートを登録したとき」
    （無料登録だけでよい。有料転換は条件にしない）。
  * UN: 両方の無料期間を1ヶ月（30日）延ばす（1ヶ月→2ヶ月）。確定条件は
    「招待された人のお支払い方法の登録が完了したとき」。
  * 共通: 招待1人ごとに30日ずつ積み上がり、特典の残りは最大90日（3ヶ月）まで。
    自分自身の招待は不可。すでに有料課金中の人には、無料期間の代わりに
    次回請求から1ヶ月分を差し引く（Stripe 顧客残高クレジット）。
- 保存先は Supabase の RPC（deploy/referral.sql）。SQL をまだ実行していない環境でも
  画面が止まらないよう、`fetch_status` は None を返して「準備中」に落とす。

このモジュールは stdlib だけで動く（stripe と同じく、通信は呼び出し側が
base_url / api_key / token を渡す）。Streamlit には依存しない。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))

# アプリ識別子（un_billing.APP_* と同じ値）。
APP_RESHITORU = "reshitoru"
APP_UN = "un"
REFERRAL_APPS = (APP_RESHITORU, APP_UN)
# 特典1ヶ月分の金額（有料課金中の人への残高クレジット用。月額プランの税込価格）。
REFERRAL_MONTHLY_PRICE_JPY = {APP_RESHITORU: 550, APP_UN: 880}
# 特典の渡し方: trial=Supabase の無料期間を延ばす / stripe_trial=Stripe の
# 無料期間（trial_end）を延ばす / credit=Stripe 顧客残高へ1ヶ月分を入れる。
REWARD_TRIAL = "trial"
REWARD_STRIPE_TRIAL = "stripe_trial"
REWARD_CREDIT = "credit"

# 無料お試しは「1日（JST）」10件まで。日付が変わると 0 に戻る。
FREE_DAILY_LIMIT = 10
# 友達紹介1人につき30日、合計は最大90日（3ヶ月）まで。
TRIAL_DAYS = 30
TRIAL_MAX_DAYS = 90
# レシー撮る FREE の月の上限（招待の文面でも使う。経緯は「月の無料枠」の節）。
FREE_MONTHLY_LIMIT = 30
# 招待コードは紛らわしい文字（0/O/1/I）を避けた 8 文字（A-Z 2-9）。
CODE_RE = re.compile(r"^[A-Z0-9]{4,16}$")


def normalize_referral_app(value) -> str:
    """アプリ識別子を reshitoru / un に寄せる（不明な値は UN 扱い）。"""
    text = str(value or "").strip().lower()
    if text in (APP_RESHITORU, "pro", "kakutei_pro", "kakutei-mobile"):
        return APP_RESHITORU
    return APP_UN


_COMMON_MESSAGES = {
    "invalid_code": "招待コードが見つかりませんでした。送られてきたリンクをもう一度ご確認ください。",
    "self_referral": "自分の招待リンクは使えません。友達に送って使ってもらいましょう。",
    "already_claimed": "このアカウントは、すでにこのアプリの友達紹介を受け取っています。",
    "mutual": "お互いの招待リンクを使うことはできません（1組につき1回まで）。",
    "no_pending": "確定できる招待が見つかりませんでした。",
}

CLAIM_MESSAGES_BY_APP = {
    APP_RESHITORU: {
        **_COMMON_MESSAGES,
        "ok": "友達紹介の特典を受け取りました。お互いにStandard 1ヶ月無料になりました。",
        "pending": (
            "招待を受け付けました。最初のレシートを登録すると、"
            "お互いにStandard 1ヶ月無料になります。"
        ),
        "confirmed": "友達紹介の特典が確定しました。お互いにStandard 1ヶ月無料です。",
        "already_confirmed": "友達紹介の特典は、すでに確定しています。",
    },
    APP_UN: {
        **_COMMON_MESSAGES,
        "ok": "友達紹介の特典を受け取りました。お互いに無料期間が1ヶ月延びました。",
        "pending": (
            "招待を受け付けました。お支払い方法の登録が完了すると、"
            "お互いに無料期間が1ヶ月延びます。"
        ),
        "confirmed": "友達紹介の特典が確定しました。お互いに無料期間が1ヶ月延びました。",
        "already_confirmed": "友達紹介の特典は、すでに確定しています。",
    },
}
# 旧名（UN の文面）。新しい画面は claim_message(reason, app) を使う。
CLAIM_MESSAGES = CLAIM_MESSAGES_BY_APP[APP_UN]

# レシー撮るの Google Play 版アプリ（?app=android）で出す招待の文面。
# プラン名（Standard）・料金・請求の話は出さず、増える件数だけを伝える。
_APP_VIEW_BENEFIT = "お互いに1ヶ月間、月1,000件まで読み取れる"
APP_VIEW_CLAIM_MESSAGES = {
    "ok": f"友達紹介の特典を受け取りました。{_APP_VIEW_BENEFIT}ようになりました。",
    "pending": (
        "招待を受け付けました。最初のレシートを登録すると、"
        f"{_APP_VIEW_BENEFIT}ようになります。"
    ),
    "confirmed": f"友達紹介の特典が確定しました。{_APP_VIEW_BENEFIT}ようになりました。",
}
APP_VIEW_INVITE_BANNER = (
    "友達からの招待で来ました。メール確認とログインのあと、最初のレシートを登録すると、"
    f"{_APP_VIEW_BENEFIT}ようになります（最大3ヶ月まで）。"
)
APP_VIEW_CARD_BODY = (
    "レシー撮るは月30件まで無料で使えます。\n"
    "招待リンクから友達が登録し、最初のレシートを登録すると、友達もあなたも"
    "1ヶ月（30日）間、月1,000件まで読み取れます。"
    "招待1人ごとに1ヶ月ずつ延びて、最大3ヶ月（90日）まで。"
    "すでに月1,000件まで使える方への特典は、ウェブ版の利用規約のとおりです。"
)


def _is_app_view(app, app_view: bool) -> bool:
    """Play 版の文面を使うか（Play 版アプリはレシー撮るだけ）。"""
    return bool(app_view) and normalize_referral_app(app) == APP_RESHITORU

# UN のカード見出し。レシー撮るは「無料アプリの紹介」を先に伝える（2026-12-28 ONLEE 指示）。
CARD_TITLE = "友達紹介で 互いに1ヶ月無料"
CARD_TITLES = {
    APP_RESHITORU: "無料アプリを友達に紹介",
    APP_UN: CARD_TITLE,
}
CARD_BODIES = {
    APP_RESHITORU: (
        f"レシー撮るは月{FREE_MONTHLY_LIMIT}件まで無料で使えます。\n"
        "招待リンクから友達が登録し、最初のレシートを登録すると、友達もあなたも"
        "有料プランのStandard（月1,000件まで）が1ヶ月（30日）無料になります。"
        "招待1人ごとに1ヶ月ずつ延びて、最大3ヶ月（90日）まで。"
        "すでにStandardの方は、次回請求から1ヶ月分が差し引かれます。"
    ),
    APP_UN: (
        "招待リンクから友達が登録し、お支払い方法の登録が完了すると、友達もあなたも"
        "無料期間が1ヶ月（30日）延びます（1ヶ月→2ヶ月）。"
        "招待1人ごとに1ヶ月ずつ延びて、最大3ヶ月（90日）まで。"
        "すでに課金が始まっている方は、次回請求から1ヶ月分が差し引かれます。"
    ),
}
# 旧名（UN の文面）。新しい画面は card_body(app) を使う。
CARD_BODY = CARD_BODIES[APP_UN]


def card_title(app: str = APP_UN) -> str:
    return CARD_TITLES[normalize_referral_app(app)]


def card_body(app: str = APP_UN, app_view: bool = False) -> str:
    if _is_app_view(app, app_view):
        return APP_VIEW_CARD_BODY
    return CARD_BODIES[normalize_referral_app(app)]


# ==========================================
# 日時（日本時間）
# ==========================================
def to_utc(value=None) -> datetime | None:
    """datetime / ISO 文字列を UTC の aware datetime にする（解釈できなければ None）。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value).strip()
        if not text:
            return None
        text = text.replace("Z", "+00:00")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
    if moment.tzinfo is None:
        # Supabase の timestamptz は UTC。naive は UTC とみなす。
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def jst_now(now=None) -> datetime:
    """日本時間の現在（テストでは now を渡して固定できる）。"""
    moment = to_utc(now)
    if moment is None:
        return datetime.now(timezone.utc).astimezone(JST)
    return moment.astimezone(JST)


def day_key(now=None) -> str:
    """日本時間の「今日」を YYYY-MM-DD で返す（無料枠の区切り）。"""
    return jst_now(now).strftime("%Y-%m-%d")


def jst_date(value) -> date | None:
    moment = to_utc(value)
    return moment.astimezone(JST).date() if moment else None


# ==========================================
# 1日の無料枠
# ==========================================
def normalize_usage(raw, now=None) -> dict:
    """{'date': 'YYYY-MM-DD', 'count': n} に整える。日付が変わっていれば 0 に戻す。"""
    today = day_key(now)
    if not isinstance(raw, dict):
        return {"date": today, "count": 0}
    try:
        count = max(0, int(raw.get("count") or 0))
    except (TypeError, ValueError):
        count = 0
    if str(raw.get("date") or "") != today:
        return {"date": today, "count": 0}
    return {"date": today, "count": count}


def bump_usage(raw, add: int = 1, now=None) -> dict:
    """登録1件ごとに今日の件数を増やす（日付が変わっていれば 1 から数え直す）。"""
    usage = normalize_usage(raw, now)
    usage["count"] += max(0, int(add))
    return usage


def daily_remaining(used, limit: int = FREE_DAILY_LIMIT) -> int:
    try:
        used_int = max(0, int(used))
    except (TypeError, ValueError):
        used_int = 0
    return max(0, int(limit) - used_int)


def count_registered_today(created_values, now=None) -> int:
    """クラウドの created_at 一覧から、日本時間の今日に登録された件数を数える。

    列が無い（空文字）・解釈できない値は数えない。ログイン無料会員が、別の端末や
    再読み込みのあとでも同じ1日の枠を引き継げるようにするための補助。
    """
    today = jst_now(now).date()
    count = 0
    for value in created_values or []:
        moment = to_utc(value)
        if moment and moment.astimezone(JST).date() == today:
            count += 1
    return count


def daily_status_text(used, limit: int = FREE_DAILY_LIMIT, suffix: str = "") -> str:
    return f"無料お試し 本日残り {daily_remaining(used, limit)}/{int(limit)} 件{suffix}"


def free_badge_text(limit: int = FREE_DAILY_LIMIT) -> str:
    return f"無料お試し ・ 1日{int(limit)}件まで"


def limit_reached_text(limit: int = FREE_DAILY_LIMIT) -> str:
    return (
        f"本日の無料お試し（1日{int(limit)}件）に達しました。日本時間の0時にリセットされ、"
        "また無料で使えます。今日の分を続けるには、UN メンバーシップをご登録ください。"
    )


def is_daily_limit_reached(used, limit: int = FREE_DAILY_LIMIT) -> bool:
    return daily_remaining(used, limit) <= 0


# ==========================================
# 月の無料枠（Pro の無料お試し）
# ==========================================
# Pro（レシー撮る）の無料お試しは「月（JST）30件」まで（2026-12-17 ONLEE 決定。
# それまでは月150件）。毎月1日（日本時間）にリセット。
# 以前の日割り（1日10件）だと月末に領収書の山をまとめて撮る人が初日に壁に当たるため、
# 月単位で数える形にした（2026-12-10 決定）。
# 値は FREE_MONTHLY_LIMIT（上の定数）。
# レシー撮るStandardの上限（2026-12-11 決定）。無料体験は無く、
# Standard転換でFREE月30件 → 月1,000件になる。
PAID_MONTHLY_LIMIT = 1000


def month_key(now=None) -> str:
    """日本時間の「今月」を YYYY-MM で返す（月の無料枠の区切り）。"""
    return jst_now(now).strftime("%Y-%m")


def normalize_monthly_usage(raw, now=None) -> dict:
    """{'month': 'YYYY-MM', 'count': n} に整える。月が変わっていれば 0 に戻す。"""
    month = month_key(now)
    if not isinstance(raw, dict):
        return {"month": month, "count": 0}
    try:
        count = max(0, int(raw.get("count") or 0))
    except (TypeError, ValueError):
        count = 0
    if str(raw.get("month") or "") != month:
        return {"month": month, "count": 0}
    return {"month": month, "count": count}


def bump_monthly_usage(raw, add: int = 1, now=None) -> dict:
    """登録1件ごとに今月の件数を増やす（月が変わっていれば 1 から数え直す）。"""
    usage = normalize_monthly_usage(raw, now)
    usage["count"] += max(0, int(add))
    return usage


def monthly_remaining(used, limit: int = FREE_MONTHLY_LIMIT) -> int:
    try:
        used_int = max(0, int(used))
    except (TypeError, ValueError):
        used_int = 0
    return max(0, int(limit) - used_int)


def count_registered_this_month(created_values, now=None) -> int:
    """クラウドの created_at 一覧から、日本時間の今月に登録された件数を数える。

    月の判定はレコードの日時を日本時間に直した年月で行う（JST の月境界）。
    列が無い（空文字）・解釈できない値は数えない。ログイン無料会員が、別の端末や
    再読み込みのあとでも同じ月の枠を引き継げるようにするための補助。
    """
    current = jst_now(now)
    count = 0
    for value in created_values or []:
        moment = to_utc(value)
        if not moment:
            continue
        jst_moment = moment.astimezone(JST)
        if (jst_moment.year, jst_moment.month) == (current.year, current.month):
            count += 1
    return count


def monthly_status_text(used, limit: int = FREE_MONTHLY_LIMIT, suffix: str = "") -> str:
    return (
        f"FREE 今月の使用 {int(used or 0)}/{int(limit)} 件"
        f"（残り {monthly_remaining(used, limit)} 件）{suffix}"
    )


def monthly_free_badge_text(limit: int = FREE_MONTHLY_LIMIT) -> str:
    return f"FREE ・ 月{int(limit)}件まで"


def monthly_limit_reached_text(
    limit: int = FREE_MONTHLY_LIMIT, *, paid: bool = False, app_view: bool = False
) -> str:
    if paid:
        return (
            f"今月のStandard上限（月{int(limit):,}件）に達しました。"
            "毎月1日（日本時間）にリセットされ、また読み取れるようになります。"
        )
    reset_note = (
        f"今月のFREE（月{int(limit)}件）に達しました。毎月1日（日本時間）にリセットされ、"
        "またFREEで使えます。"
    )
    if app_view:  # Google Play 版アプリでは有料プランと料金を案内しない
        return reset_note
    return (
        f"{reset_note}今月さらに登録するには、Standard"
        f"（月{PAID_MONTHLY_LIMIT:,}件まで・月額550円）をご検討ください。"
    )


def is_monthly_limit_reached(used, limit: int = FREE_MONTHLY_LIMIT) -> bool:
    return monthly_remaining(used, limit) <= 0


# ==========================================
# 招待コードとリンク
# ==========================================
def normalize_code(raw) -> str:
    """招待コードを A-Z0-9 に寄せる（小文字・空白・記号は落とす）。"""
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    text = re.sub(r"[^A-Za-z0-9]", "", str(raw or ""))
    return text.upper()[:16]


def is_valid_code(raw) -> bool:
    """招待コードとして受け付けられる形か（長すぎるものは切り捨てないで弾く）。"""
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    text = re.sub(r"[^A-Za-z0-9]", "", str(raw or "")).upper()
    return bool(CODE_RE.fullmatch(text))


def referral_link(base_url: str, code) -> str:
    base = str(base_url or "").strip().rstrip("/")
    if not base or not is_valid_code(code):
        return ""
    return f"{base}/?ref={urllib.parse.quote(normalize_code(code))}"


def share_text(link: str, app: str = APP_UN, app_view: bool = False) -> str:
    if _is_app_view(app, app_view):
        text = (
            "レシー撮るは、レシートを撮るだけで明細になるアプリです。"
            f"月{FREE_MONTHLY_LIMIT}件まで無料で使えます。"
            "このリンクから会員登録して最初のレシートを登録すると、"
            f"{_APP_VIEW_BENEFIT}特典もあります。"
        )
    elif normalize_referral_app(app) == APP_RESHITORU:
        text = (
            "レシー撮るは、レシートを撮るだけで明細になるアプリです。"
            f"月{FREE_MONTHLY_LIMIT}件まで無料で使えます。"
            "このリンクから会員登録して最初のレシートを登録すると、"
            "お互いに有料プランのStandardが1ヶ月無料になる特典もあります。"
        )
    else:
        text = (
            "UN（金持ちのキャッシュフロー）。"
            "このリンクから登録してお支払い方法を登録すると、"
            "お互いに無料期間が1ヶ月延びます。"
        )
    return f"{text} {link}".strip()


def share_targets(link: str, app: str = APP_UN, app_view: bool = False) -> dict:
    """共有ボタン用の URL（LINE / X / メール）。リンクが無ければ空。"""
    if not link:
        return {}
    normalized = normalize_referral_app(app)
    text = share_text(link, normalized, app_view)
    subject = (
        "レシー撮る（友達紹介）"
        if normalized == APP_RESHITORU
        else "UN｜金持ちのキャッシュフロー（友達紹介）"
    )
    return {
        "line": "https://line.me/R/msg/text/?" + urllib.parse.quote(f"{text}"),
        "x": "https://twitter.com/intent/tweet?" + urllib.parse.urlencode({"text": text}),
        # mailto は空白を「+」にすると本文にそのまま「+」が出るので %20 にする。
        "mail": "mailto:?"
        + urllib.parse.urlencode(
            {"subject": subject, "body": text}, quote_via=urllib.parse.quote
        ),
    }


# ==========================================
# 友達紹介の無料体験（30日 × 最大90日）
# ==========================================
def extend_trial_end(current_end=None, now=None, days: int = TRIAL_DAYS, max_days: int = TRIAL_MAX_DAYS) -> datetime:
    """体験の終了日時を「今日から days 日」延ばす（最大 max_days 日先まで）。

    まだ体験中なら残りの上に積み上げる。終わっていれば今日から数え直す。
    返り値は UTC の aware datetime。
    """
    now_dt = to_utc(now) or datetime.now(timezone.utc)
    base = now_dt
    end = to_utc(current_end)
    if end and end > now_dt:
        base = end
    extended = base + timedelta(days=max(1, int(days)))
    cap = now_dt + timedelta(days=max(1, int(max_days)))
    return min(extended, cap)


def trial_active(trial_end, now=None) -> bool:
    end = to_utc(trial_end)
    if not end:
        return False
    now_dt = to_utc(now) or datetime.now(timezone.utc)
    return end > now_dt


def trial_days_left(trial_end, now=None) -> int:
    """残り日数（24時間未満の端数は1日として数える）。"""
    end = to_utc(trial_end)
    if not end:
        return 0
    now_dt = to_utc(now) or datetime.now(timezone.utc)
    seconds = (end - now_dt).total_seconds()
    if seconds <= 0:
        return 0
    return max(1, int(math.ceil(seconds / 86400.0)))


def trial_label(trial_end, now=None, app: str = APP_UN, app_view: bool = False) -> str:
    """会員ラベル用（特典期間中だけ）。"""
    if not trial_active(trial_end, now):
        return ""
    days = trial_days_left(trial_end, now)
    if _is_app_view(app, app_view):
        return f"友達紹介の特典 残り {days}日"
    if normalize_referral_app(app) == APP_RESHITORU:
        return f"Standard無料期間（友達紹介）残り {days}日"
    return f"友達紹介トライアル 残り {days}日（最大3ヶ月）"


def trial_summary(
    trial_end,
    invite_count=0,
    now=None,
    app: str = APP_UN,
    claim_status: str = "",
    app_view: bool = False,
) -> str:
    """紹介カードに出す、いまの特典の状態（アプリ別）。"""
    normalized = normalize_referral_app(app)
    try:
        invites = max(0, int(invite_count or 0))
    except (TypeError, ValueError):
        invites = 0
    if trial_active(trial_end, now):
        if _is_app_view(normalized, app_view):
            base = f"紹介特典中：残り {trial_days_left(trial_end, now)}日（最大3ヶ月）"
        elif normalized == APP_RESHITORU:
            base = (
                f"Standard無料期間中：残り {trial_days_left(trial_end, now)}日"
                "（最大3ヶ月）"
            )
        else:
            base = f"無料体験中：残り {trial_days_left(trial_end, now)}日（最大3ヶ月）"
        return f"{base}・招待 {invites}人" if invites else base
    if str(claim_status or "").strip() == "pending":
        if _is_app_view(normalized, app_view):
            return f"招待を受け付けました（最初のレシート登録で、{_APP_VIEW_BENEFIT}ようになります）"
        if normalized == APP_RESHITORU:
            return (
                "招待を受け付けました（最初のレシート登録で、"
                "お互いにStandard 1ヶ月無料になります）"
            )
        return (
            "招待を受け付けました（お支払い方法の登録で、"
            "お互いに無料期間が1ヶ月延びます）"
        )
    if invites:
        return f"招待 {invites}人（特典期間は終了しました）"
    if _is_app_view(normalized, app_view):
        return (
            "まだ特典は始まっていません"
            f"（友達が最初のレシートを登録すると、{_APP_VIEW_BENEFIT}ようになります）"
        )
    if normalized == APP_RESHITORU:
        return (
            "まだ特典は始まっていません"
            "（友達が最初のレシートを登録すると、お互いにStandard 1ヶ月無料）"
        )
    return (
        "まだ特典は始まっていません"
        "（友達がお支払い方法を登録すると、お互いに無料期間が1ヶ月延長）"
    )


def is_self_referral(inviter_email, invitee_email) -> bool:
    """自分自身の招待コードを使おうとしていないか（大小文字・空白は無視）。"""
    a = str(inviter_email or "").strip().lower()
    b = str(invitee_email or "").strip().lower()
    return bool(a and b and a == b)


def claim_message(reason, app: str = APP_UN, app_view: bool = False) -> str:
    messages = CLAIM_MESSAGES_BY_APP[normalize_referral_app(app)]
    key = str(reason or "").strip()
    if _is_app_view(app, app_view) and key in APP_VIEW_CLAIM_MESSAGES:
        return APP_VIEW_CLAIM_MESSAGES[key]
    return messages.get(key, messages["invalid_code"])


# ==========================================
# 確定条件と特典の渡し方（アプリ別）
# ==========================================
# Stripe 契約状態のうち「お支払い方法の登録が完了している」とみなすもの。
PAYMENT_REGISTERED_STATUSES = ("trialing", "active", "past_due")


def confirm_ready(
    app: str, *, receipt_count: int = 0, billing_status: str = ""
) -> bool:
    """紹介特典を確定できる状態か（アプリ別の確定条件）。

    レシー撮る: 招待された人が最初のレシートを登録済み（1件以上）。
    UN: 招待された人のお支払い方法の登録が完了（Stripe 契約が
    trialing / active / past_due のいずれか）。
    """
    if normalize_referral_app(app) == APP_RESHITORU:
        try:
            return int(receipt_count or 0) >= 1
        except (TypeError, ValueError):
            return False
    return str(billing_status or "").strip().lower() in PAYMENT_REGISTERED_STATUSES


def decide_reward_mode(app: str, billing_status: str = "") -> str:
    """特典の渡し方を、受け取る人の契約状態から決める。

    - UN で無料期間中（trialing）: Stripe の trial_end を30日延ばす
      （1ヶ月→2ヶ月。招待が重なればその分だけ延び、上限は今日から90日）。
    - すでに課金中（active / past_due。レシー撮るは trialing も含む）:
      無料期間を延ばしても意味がないため、次回請求から1ヶ月分を差し引く
      顧客残高クレジットにする。
    - 契約なし: Supabase 側の無料期間（un_trials）を延ばす。
      レシー撮るでは Standard（月1,000件）として扱われ、UN では
      会員と同じ機能が開放される。
    """
    status = str(billing_status or "").strip().lower()
    if status == "trialing" and normalize_referral_app(app) == APP_UN:
        return REWARD_STRIPE_TRIAL
    if status in PAYMENT_REGISTERED_STATUSES:
        return REWARD_CREDIT
    return REWARD_TRIAL


def credit_amount_yen(app: str, outstanding_credit_yen: int = 0) -> int:
    """残高クレジットで渡す金額（未使用クレジットが3ヶ月分を超えないよう上限）。

    無料期間の上限（今日から90日）とそろえ、未使用のクレジット残高が
    3ヶ月分に達している人には追加で入れない（0円）。
    """
    price = REFERRAL_MONTHLY_PRICE_JPY[normalize_referral_app(app)]
    try:
        outstanding = max(0, int(outstanding_credit_yen or 0))
    except (TypeError, ValueError):
        outstanding = 0
    cap = price * (TRIAL_MAX_DAYS // TRIAL_DAYS)
    return max(0, min(price, cap - outstanding))


def reward_idempotency_key(app: str, invitee_email: str, side: str) -> str:
    """残高クレジットの二重付与を防ぐ冪等キー（招待1件・片側につき1つ）。"""
    digest = hashlib.sha256(
        f"{normalize_referral_app(app)}:{str(invitee_email or '').strip().lower()}:{side}".encode(
            "utf-8"
        )
    ).hexdigest()[:32]
    return f"referral-{normalize_referral_app(app)}-{side}-{digest}"


def customer_outstanding_credit_yen(stripe_module, api_key: str, customer_id: str) -> int:
    """Stripe 顧客残高のうち、未使用クレジット（円・正の値）を返す。

    残高がマイナス＝次回請求から差し引かれるクレジット。取得できないときは
    0（上限判定を緩める側）に倒す。呼び出し側は例外を握ってよい。
    """
    if stripe_module is None or not api_key or not customer_id:
        return 0
    stripe_module.api_key = api_key
    customer = stripe_module.Customer.retrieve(customer_id)
    balance = customer.get("balance") if isinstance(customer, dict) else getattr(
        customer, "balance", 0
    )
    try:
        return max(0, -int(balance or 0))
    except (TypeError, ValueError):
        return 0


def apply_stripe_reward(stripe_module, api_key: str, reward: dict, snapshot) -> bool:
    """確定済み特典のうち Stripe 側の処理（trial_end 延長／残高クレジット）を行う。

    reward は parse_status / parse_confirm の pending_rewards の1件。
    snapshot は受け取る人の BillingSubscription（un_billing）。
    どちらも冪等: trial_end は絶対日時への設定、クレジットは冪等キー付き。
    処理できたら True（trial 方式は DB 側で完了しているため常に True）。
    """
    kind = str((reward or {}).get("kind") or "").strip()
    if kind == REWARD_TRIAL or not kind:
        return True
    if stripe_module is None or not api_key or snapshot is None:
        return False
    stripe_module.api_key = api_key
    if kind == REWARD_STRIPE_TRIAL:
        target = to_utc(reward.get("ends_at"))
        subscription_id = str(getattr(snapshot, "subscription_id", "") or "")
        if not target or not subscription_id:
            return False
        current_end = to_utc(getattr(snapshot, "trial_end", None))
        if current_end and current_end >= target:
            return True  # すでに延びている（二重に延ばさない）
        stripe_module.Subscription.modify(
            subscription_id,
            trial_end=int(target.timestamp()),
            proration_behavior="none",
        )
        return True
    if kind == REWARD_CREDIT:
        customer_id = str(getattr(snapshot, "customer_id", "") or "")
        try:
            amount = int(reward.get("amount_jpy") or 0)
        except (TypeError, ValueError):
            amount = 0
        if amount <= 0:
            return True  # 上限到達などで0円確定（付与なしで完了扱い）
        if not customer_id:
            return False
        stripe_module.Customer.create_balance_transaction(
            customer_id,
            amount=-amount,
            currency="jpy",
            description="友達紹介特典（1ヶ月分）",
            idempotency_key=str(reward.get("idempotency_key") or "")
            or reward_idempotency_key(
                reward.get("app", APP_UN),
                reward.get("invitee_email", ""),
                reward.get("side", ""),
            ),
        )
        return True
    return False


# ==========================================
# RPC の戻り値
# ==========================================
def _as_dict(payload) -> dict:
    data = payload
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return {}
    if isinstance(data, list):
        data = data[0] if data else {}
    return data if isinstance(data, dict) else {}


def _parse_reward(raw, app: str) -> dict:
    """確定済み特典1件（Stripe 側の処理が残っているもの）を整える。"""
    data = raw if isinstance(raw, dict) else {}
    invitee = str(data.get("invitee_email") or "").strip().lower()
    side = str(data.get("side") or "").strip()
    end = to_utc(data.get("ends_at"))
    try:
        amount = max(0, int(data.get("amount_jpy") or 0))
    except (TypeError, ValueError):
        amount = 0
    normalized = normalize_referral_app(data.get("app") or app)
    return {
        "app": normalized,
        "invitee_email": invitee,
        "inviter_email": str(data.get("inviter_email") or "").strip().lower(),
        "side": side,
        "kind": str(data.get("kind") or "").strip(),
        "amount_jpy": amount,
        "ends_at": end.isoformat() if end else "",
        "idempotency_key": reward_idempotency_key(normalized, invitee, side),
    }


def _parse_rewards(raw, app: str) -> list:
    if not isinstance(raw, list):
        return []
    return [_parse_reward(item, app) for item in raw if isinstance(item, dict)]


def parse_status(payload, app: str = APP_UN) -> dict:
    """un_referral_status(p_app) の戻りを、画面で使う形に整える。"""
    data = _as_dict(payload)
    normalized = normalize_referral_app(data.get("app") or app)
    try:
        invites = max(0, int(data.get("invite_count") or 0))
    except (TypeError, ValueError):
        invites = 0
    end = to_utc(data.get("trial_ends_at"))
    return {
        "app": normalized,
        "code": normalize_code(data.get("code")),
        "trial_ends_at": end.isoformat() if end else "",
        "invite_count": invites,
        "invited_by": str(data.get("invited_by") or "").strip().lower(),
        # 自分が招待された側の状態（pending=確定条件待ち / confirmed=確定済み）
        "claim_status": str(data.get("claim_status") or "").strip(),
        # Stripe 側の処理（trial_end 延長・残高クレジット）が残っている特典
        "pending_rewards": _parse_rewards(data.get("pending_rewards"), normalized),
        "legacy": bool(data.get("legacy")),
    }


def parse_claim(payload, app: str = APP_UN) -> dict:
    """un_referral_claim(p_code, p_app) の戻りを整える。

    受付（pending）も成功として扱う。特典の付与は確定条件を満たした時点で
    confirm() が行う。
    """
    data = _as_dict(payload)
    normalized = normalize_referral_app(data.get("app") or app)
    reason = str(data.get("reason") or "").strip() or (
        "pending" if data.get("ok") else "invalid_code"
    )
    return {
        "ok": bool(data.get("ok")) and reason in ("ok", "pending"),
        "reason": reason,
        "message": claim_message(reason, normalized),
        "app": normalized,
        "inviter_email": str(
            data.get("inviter_email") or data.get("invited_by") or ""
        ).strip().lower(),
    }


def parse_confirm(payload, app: str = APP_UN) -> dict:
    """un_referral_confirm(...) の戻りを整える（冪等: 再呼び出しでも同じ内容）。"""
    data = _as_dict(payload)
    normalized = normalize_referral_app(data.get("app") or app)
    reason = str(data.get("reason") or "").strip() or (
        "confirmed" if data.get("ok") else "no_pending"
    )
    end = to_utc(data.get("trial_ends_at"))
    inviter_end = to_utc(data.get("inviter_trial_ends_at"))
    try:
        invites = max(0, int(data.get("invite_count") or 0))
    except (TypeError, ValueError):
        invites = 0
    return {
        "ok": bool(data.get("ok")) and reason in ("confirmed", "already_confirmed"),
        "reason": reason,
        "message": claim_message(reason, normalized),
        "app": normalized,
        "inviter_email": str(data.get("inviter_email") or "").strip().lower(),
        "trial_ends_at": end.isoformat() if end else "",
        "inviter_trial_ends_at": inviter_end.isoformat() if inviter_end else "",
        "invite_count": invites,
        "pending_rewards": _parse_rewards(data.get("pending_rewards"), normalized),
    }


# ==========================================
# Supabase RPC（deploy/referral.sql）
# ==========================================
class ReferralUnavailable(RuntimeError):
    """deploy/referral.sql がまだ適用されていない（または通信できない）。"""


class ReferralError(RuntimeError):
    """RPC が返した業務エラー。"""


_UNAVAILABLE_MARKERS = (
    "pgrst202",
    "does not exist",
    "could not find the function",
    "undefined table",
    "42p01",
    "42883",
    "un_referral",
)


def _rpc(base_url: str, api_key: str, token: str, function: str, payload: dict, timeout: int = 12):
    base = str(base_url or "").rstrip("/")
    if not base or not api_key or not token:
        raise ReferralUnavailable("Supabase の設定がありません。")
    url = f"{base}/rest/v1/rpc/{function}"
    data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "apikey": api_key,
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        lowered = body.lower()
        if exc.code == 404 or any(marker in lowered for marker in _UNAVAILABLE_MARKERS):
            raise ReferralUnavailable(body[:300]) from exc
        raise ReferralError(body[:300]) from exc
    except Exception as exc:  # 通信エラー → 画面は「準備中」に落とす
        raise ReferralUnavailable(str(exc)) from exc
    if not body:
        return {}
    try:
        return json.loads(body)
    except ValueError:
        return {}


def fetch_status(
    base_url: str, api_key: str, token: str, app: str = APP_UN
) -> dict | None:
    """自分の招待コードと特典の残りを取る。SQL 未適用・通信不可なら None。

    アプリ別 SQL が未適用の環境では、旧シグネチャ（引数なし）で読み直して
    従来の表示・会員判定を途切れさせない（legacy=True）。新しい受付
    （claim）は旧 SQL では行わず「準備中」に落とす。
    """
    normalized = normalize_referral_app(app)
    try:
        return parse_status(
            _rpc(base_url, api_key, token, "un_referral_status", {"p_app": normalized}),
            normalized,
        )
    except (ReferralUnavailable, ReferralError):
        pass
    try:
        legacy = parse_status(
            _rpc(base_url, api_key, token, "un_referral_status", {}), normalized
        )
    except (ReferralUnavailable, ReferralError):
        return None
    legacy["legacy"] = True
    return legacy


def claim(
    base_url: str, api_key: str, token: str, code, app: str = APP_UN
) -> dict:
    """招待コードを受け付ける（呼び出した本人＝被招待者）。

    この時点では特典は付かない。確定条件（レシー撮る: 最初のレシート登録 /
    UN: お支払い方法の登録）を満たしたときに confirm() で付与する。
    SQL 未適用なら ReferralUnavailable。
    """
    normalized = normalize_referral_app(app)
    clean = normalize_code(code)
    if not is_valid_code(clean):
        return parse_claim({"ok": False, "reason": "invalid_code"}, normalized)
    return parse_claim(
        _rpc(
            base_url,
            api_key,
            token,
            "un_referral_claim",
            {"p_code": clean, "p_app": normalized},
        ),
        normalized,
    )


def confirm(
    base_url: str,
    api_key: str,
    token: str,
    app: str,
    *,
    invitee_mode: str = REWARD_TRIAL,
    inviter_mode: str = REWARD_TRIAL,
    invitee_trial_end=None,
    inviter_trial_end=None,
    invitee_credit_jpy: int = 0,
    inviter_credit_jpy: int = 0,
) -> dict:
    """確定条件を満たした招待を確定し、両方へ特典を付与する（冪等）。

    invitee_mode / inviter_mode は decide_reward_mode() の結果。
    stripe_trial のときは現在の Stripe trial_end を渡し、DB 側で
    「+30日・今日から90日上限」の到達日時を確定して返す（再呼び出しでも
    同じ日時が返るため、Stripe への設定を繰り返しても二重に延びない）。
    """
    normalized = normalize_referral_app(app)

    def _iso(value):
        moment = to_utc(value)
        return moment.isoformat() if moment else None

    payload = {
        "p_app": normalized,
        "p_invitee_mode": str(invitee_mode or REWARD_TRIAL),
        "p_inviter_mode": str(inviter_mode or REWARD_TRIAL),
        "p_invitee_trial_end": _iso(invitee_trial_end),
        "p_inviter_trial_end": _iso(inviter_trial_end),
        "p_invitee_credit_jpy": max(0, int(invitee_credit_jpy or 0)),
        "p_inviter_credit_jpy": max(0, int(inviter_credit_jpy or 0)),
    }
    return parse_confirm(
        _rpc(base_url, api_key, token, "un_referral_confirm", payload), normalized
    )


def mark_reward_applied(
    base_url: str,
    api_key: str,
    token: str,
    app: str,
    invitee_email: str,
    side: str,
) -> bool:
    """Stripe 側の処理が終わった特典に印を付ける（次回から再処理しない）。"""
    try:
        result = _rpc(
            base_url,
            api_key,
            token,
            "un_referral_mark_reward",
            {
                "p_app": normalize_referral_app(app),
                "p_invitee_email": str(invitee_email or "").strip().lower(),
                "p_side": str(side or "").strip(),
            },
        )
    except (ReferralUnavailable, ReferralError):
        return False
    return bool(_as_dict(result).get("ok"))
